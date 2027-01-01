"""HALO, cluster level: the control loop.

Where it runs: in the cluster_service_manager container, on one background
thread that plans every five seconds.
Used for: turning worker measurements into routing weights. It plans the local
load with halo_model.py, reports overflow and spare capacity to the root, and
sends the weights to the workers over MQTT.
"""

import atexit
import logging
import math
import time
import uuid
from copy import deepcopy
from dataclasses import asdict
from threading import Event, Lock, Thread

from algorithms.halo_model import HaloModel
from algorithms.halo_trace import HaloTrace
from algorithms.types import ClusterSummary, RootUpdate, WorkerReport, WorkerUpdate


class Halo(HaloModel):
    """Local base-cost solver; the root sees only capacity left after this plan.

    One class thread joins worker windows to registered routes, solves local
    rows with HaloModel and publishes worker snapshots and the root summary.
    """

    def __init__(self, interval_seconds: float = 5.0, *, safety_margin: float = 0.1,
                 queue_weight: float = 1.0, failure_penalty: float = 1.0,
                 unobserved_failure_rate: float = 0.0):
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("Algorithm interval must be a finite positive number")
        super().__init__(safety_margin=safety_margin, queue_weight=queue_weight,
                         failure_penalty=failure_penalty,
                         unobserved_failure_rate=unobserved_failure_rate)
        self.interval_seconds = interval_seconds
        self._epoch = uuid.uuid4().hex
        self._sequence = 0
        self._stopped = Event()
        self._wake = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        # Receivers replace pending inputs. Only the class loop changes plans.
        self._pending: dict[tuple[str, str], tuple[str, WorkerReport]] = {}
        self._pending_root: RootUpdate | None = None
        self._reports: dict[tuple[str, str], WorkerReport] = {}
        self._streams: dict[tuple[str, str], dict] = {}
        self._estimates: dict[str, dict] = {}
        self._plans: dict[str, dict] = {}
        self._known_sources: dict[tuple[str, str], dict] = {}
        # Last measured path failure ratio per (service, source) and destination.
        self._failures: dict[tuple[str, str], dict[str, float]] = {}
        # A revision changes on worker input; a sequence identifies publication.
        self._revision = 0
        self._planned_revision = -1
        self._cycle_lock = Lock()
        self._root_update: RootUpdate | None = None
        self._root_stream: dict = {}
        self._outbox: ClusterSummary | None = None
        self._sending_root = False
        self._summary: ClusterSummary | None = None
        self._published_workers: set[str] = set()
        self._trace = HaloTrace()

    def start(self) -> None:
        """Start exactly one class-owned computation/publication thread."""
        with self._lock:
            if self._thread is not None:
                return
            self._thread = Thread(target=self._run, name="cluster-balancing", daemon=True)
            self._thread.start()
            atexit.register(self.stop)

    def stop(self) -> None:
        """Wake the class loop so shutdown does not wait for its next cycle."""
        self._stopped.set()
        self._wake.set()

    def _run(self) -> None:
        # Root events must not reset the five-second local-solve deadline.
        # One class thread handles both kinds of work; HTTP creates no threads.
        next_cycle = time.monotonic() + self.interval_seconds
        while not self._stopped.is_set():
            self._wake.wait(max(0.0, next_cycle - time.monotonic()))
            self._wake.clear()
            if self._stopped.is_set():
                return
            try:
                self.process_root_update()
                if time.monotonic() >= next_cycle:
                    self.tick()
                    next_cycle = time.monotonic() + self.interval_seconds
            except Exception:
                logging.getLogger("cluster_service_manager").exception(
                    "Balancing cycle failed; keeping existing routes"
                )
                next_cycle = time.monotonic() + self.interval_seconds

    def on_worker_report(
        self, worker_id: str, report: WorkerReport
    ) -> None:
        """Check report headers/counters and keep the latest pending worker window."""
        if not report.epoch:  # A rolling-upgrade scaffold carries no measurements.
            return
        now = time.time()
        if type(report.schema) is not int or report.schema != 1 or report.kind not in {"telemetry", "paths"}:
            raise ValueError("Unsupported HALO report schema or kind")
        self.check_window(report.start, report.end, now)
        if any(not isinstance(values, list) or len(values) > 4096
               for values in (report.instances, report.sources, report.paths)):
            raise ValueError("HALO report exceeds its bounded collection size")
        self.validate_payload(report, now)
        with self._lock:
            key = (worker_id, report.kind)
            previous = self._streams.get(key)
            accepted = self.accept_stream(previous, report.epoch, report.sequence, report.end)
            if accepted is None:
                return
            self._streams[key] = accepted
            self._pending[key] = (worker_id, deepcopy(report))
            self._revision += 1

    def tick(self) -> None:
        """Consume current worker windows, solve local rows and publish a snapshot."""
        # The timer, explicit test calls and root callback never solve concurrently.
        if not self._cycle_lock.acquire(blocking=False):
            return
        try:
            with self._lock:
                reports, self._pending = self._pending, {}
                revision = self._revision
            for worker_id, report in reports.values():
                self.process_worker_report(worker_id, report)
            now = time.time()
            if not self._reports:
                return
            if revision != self._planned_revision or any(
                    plan["valid_until"] <= now for plan in self._plans.values()):
                plans = self.build_plans(now)
                with self._lock:
                    # These plans use the reports taken at the start of this
                    # cycle. New arrivals remain pending for the next cycle;
                    # requiring a quiet input stream could prevent publication.
                    self._plans = plans
                    self._planned_revision = revision
                    self._sequence += 1
                    self._summary = self.make_summary(now)
                self.send_to_root(self._summary)
                self._trace.plans(now, self._summary.sequence, plans)
            self.publish_weights(now)
        finally:
            self._cycle_lock.release()

    def process_worker_report(self, worker_id: str, report: WorkerReport) -> None:
        """Store an already validated window on the class loop."""
        self._reports[(worker_id, report.kind)] = report

    def on_root_update(self, update: RootUpdate) -> None:
        """Validate and queue the latest root decision without waiting for a solve."""
        now = time.time()
        if not update.epoch:
            return
        if type(update.schema) is not int or update.schema != 1:
            raise ValueError("Unsupported root decision schema")
        if not isinstance(update.basis, dict) or not isinstance(update.services, list):
            raise ValueError("Invalid root decision collections")
        if len(update.basis) > 4096 or len(update.services) > 4096:
            raise ValueError("Root decision exceeds its collection bounds")
        self.check_window(update.generated_at, update.valid_until, now, future_end=True)
        if update.valid_until <= now or update.valid_until - update.generated_at > 15.1:
            raise ValueError("Expired root decision or invalid policy lifetime")
        self.validate_decisions(update.services)
        with self._lock:
            accepted = self.accept_stream(self._root_stream, update.epoch, update.sequence,
                                          update.generated_at)
            if accepted is None:
                return
            self._root_stream = accepted
            self._pending_root = deepcopy(update)
            self._wake.set()

    def process_root_update(self) -> None:
        """Apply a queued root decision to the published plan, without a new solve."""
        if not self._cycle_lock.acquire(blocking=False):
            return
        try:
            with self._lock:
                update, self._pending_root = self._pending_root, None
            if update is None:
                return
            self._root_update = update
            now = time.time()
            self.publish_weights(now)
        finally:
            self._cycle_lock.release()

    def send_to_root(self, summary: ClusterSummary) -> None:
        """Keep one HTTP sender and one replaceable pending summary."""
        with self._lock:
            self._outbox = summary
            if self._sending_root:
                return
            self._sending_root = True
        try:
            Thread(target=self.flush_root_outbox, name="halo-root-sender", daemon=True).start()
        except Exception:
            with self._lock:
                self._sending_root = False
            raise

    def flush_root_outbox(self) -> None:
        """Send the latest summary, then reuse this sender if a newer one arrived."""
        while True:
            with self._lock:
                summary, self._outbox = self._outbox, None
                if summary is None:
                    self._sending_root = False
                    return
            try:
                from interfaces import root_service_manager_requests

                root_service_manager_requests.root_balancing_report(asdict(summary))
            except Exception:
                logging.getLogger("cluster_service_manager").exception("HALO root send failed")

    @staticmethod
    def catalog() -> tuple[dict, set[str]]:
        """Read identities from the existing route and worker collections."""
        from interfaces import mongodb_requests

        workers = set(mongodb_requests.mongo_get_node_ids())
        jobs = {job["job_name"]: job for job in mongodb_requests.mongo_jobs.db.jobs.find()}
        return jobs, workers

    @staticmethod
    def destination_identity(service: str, instance: dict) -> dict:
        namespace = instance["namespace_ip"]
        address = instance["instance_ip"]
        return {"id": service + "/" + str(instance["instance_number"]) + "/" + address,
                "namespace_ip": namespace, "instance_ip": address,
                "host_id": instance["host_ip"], "host_ip": instance["host_ip"],
                "worker_id": instance["worker_id"]}

    def estimate_instance(self, identity: dict, observation: dict, duration: float,
                          now: float) -> dict | None:
        """Retain a measured estimate while fresh windows confirm the same allocation.

        An idle window has no new CPU-per-request estimate. It must not turn a
        previously calibrated, still-ready instance into an unknown cold start.
        A never-calibrated instance still needs real processing observations.
        """
        key = identity["id"]
        allocation = observation.get("allocation_id")
        if observation.get("ready") is not True or not isinstance(allocation, str) or not allocation:
            return None
        # Zero processing or zero CPU time forms no ratio; keep the last estimate.
        if observation.get("processed", 0) > 0 and observation.get("cpu_seconds", 0) > 0:
            mu, usable = self.capacity(observation, duration)
            self._estimates[key] = {"allocation": allocation, "mu": mu, "usable": usable,
                                    "calibrated_at": now}
        estimate = self._estimates.get(key)
        if (estimate is None or estimate["allocation"] != allocation
                or observation.get("allocation_valid") is not True):
            return None
        residual, queue_available = self.queue_residual(observation, duration, estimate["mu"],
                                                        estimate["usable"])
        return {**identity, "mu": estimate["mu"], "usable": estimate["usable"],
                "queue_residual": residual, "queue_available": queue_available,
                "estimate_expires": now + 15, "calibrated_at": estimate["calibrated_at"],
                "observation": observation, "window_seconds": duration}

    def build_plans(self, now: float) -> dict[str, dict]:
        """Join measured windows to registered identities before any calculation."""
        jobs, workers = self.catalog()
        active_sources = {(i.get("worker_id"), i.get("namespace_ip"))
                          for job in jobs.values() for i in job.get("instance_list", [])}
        self._known_sources = {key: item for key, item in self._known_sources.items()
                               if key[0] in jobs and (item["worker_id"], item["source_ip"]) in active_sources}
        self._failures = {key: value for key, value in self._failures.items()
                          if key in self._known_sources}
        live = {key: report for key, report in self._reports.items()
                if key[0] in workers and report.end + 15 > now}
        destinations: dict[str, list[dict]] = {}
        source_groups: dict[str, list[dict]] = {}
        expirations: dict[str, list[float]] = {}
        for (worker_id, kind), report in live.items():
            if kind != "telemetry":
                continue
            for observation in report.instances:
                service = observation["service"]
                job = jobs.get(service, {})
                registered = next((i for i in job.get("instance_list", [])
                                   if i.get("worker_id") == worker_id
                                   and i["instance_number"] == observation["instance_number"]), None)
                if registered is None:
                    continue
                identity = self.destination_identity(service, registered)
                try:
                    duration = self.number(observation.get("window_seconds", report.end - report.start),
                                           "instance window", positive=True)
                    estimate = self.estimate_instance(identity, observation, duration, now)
                except (ValueError, KeyError, TypeError):
                    estimate = None
                    logging.getLogger("cluster_service_manager").warning(
                        "HALO excluded invalid capacity for %s", identity["id"])
                if estimate:
                    destinations.setdefault(service, []).append(estimate)
                    expirations.setdefault(service, []).extend([report.end + 15, estimate["estimate_expires"]])
            for observation in report.sources:
                service = observation["service"]
                if service not in jobs:
                    continue
                source_ip = observation["source_ip"]
                if (worker_id, source_ip) not in active_sources:
                    continue
                self.validate_attempts(observation)
                vip = observation["service_ip"]
                if not any(sip.get("IpType") == "RR" and sip.get("Address") == vip
                           for sip in jobs[service].get("service_ip_list", [])):
                    continue
                item = {**deepcopy(observation), "worker_id": worker_id,
                        "demand": observation["attempts_started"] / self.number(
                            observation.get("window_seconds", report.end - report.start),
                            "source window", positive=True)}
                source_groups.setdefault(service, []).append(item)
                self._known_sources[(service, source_ip)] = deepcopy(item)
                expirations.setdefault(service, []).append(report.end + 15)
        plans = {}
        for service in sorted(set(destinations) | set(source_groups)):
            instances = destinations.get(service, [])
            sources = source_groups.get(service, [])
            # A previously observed caller with an expired or missing window is
            # not evidence of zero demand. Withhold new spare capacity, but keep
            # the last complete plan until it expires so local rows stay routable.
            if any(key[0] == service and not any(s["source_ip"] == key[1] for s in sources)
                   for key in self._known_sources):
                previous = self._plans.get(service)
                if previous and previous["valid_until"] > now:
                    plans[service] = previous
                continue
            try:
                for source in sources:
                    source["delays"] = self.source_delays(source, instances, live, now)
                plan = self.local_plan(service, sources, instances)
                plan["valid_until"] = min(expirations[service] + [
                    source["path_valid_until"] for source in sources])
                plans[service] = plan
            except (ValueError, KeyError, TypeError, ArithmeticError):
                logging.getLogger("cluster_service_manager").exception(
                    "HALO cannot plan %s from the available measurements", service)
        return plans

    def source_delays(self, source: dict, instances: list[dict], reports: dict,
                      now: float) -> dict[str, float]:
        """Combine an independent host ping, attributed failures and queue residual."""
        # NodeEngine sends CPU, requests, queues and pings in one window.
        # Accept the old paths stream only during a rolling upgrade; a newer
        # measurement wins if the two worker versions temporarily overlap.
        pings = {}
        for kind in ("paths", "telemetry"):
            report = reports.get((source["worker_id"], kind))
            for item in report.paths if report else ():
                previous = pings.get(item["host_ip"])
                if previous is None or item["measured_at"] >= previous["measured_at"]:
                    pings[item["host_ip"]] = item
        # Both addresses must agree with the route when both were reported.
        outcomes = {(item.get("namespace_ip") or "", item.get("instance_ip") or ""): item
                    for item in source.get("outcomes", [])}
        result = {}
        # With no completed outcome on a path, keep its last measured ratio.
        memory_key = (source.get("service"), source.get("source_ip"))
        remembered = self._failures.get(memory_key, {})
        failures = {}
        source["path_valid_until"] = now + 15
        source["rtts"], source["failures"] = {}, {}  # Kept for the calculation log.
        for instance in instances:
            ping = pings.get(instance["host_ip"])
            if ping is None:
                raise ValueError("A destination has no fresh measured ping")
            ping_expiry = ping.get("valid_until", ping["measured_at"] + 90)
            if ping_expiry <= now:
                raise ValueError("A destination has no fresh measured ping")
            rtt = self.number(ping["rtt_seconds"], "ping RTT")
            source["path_valid_until"] = min(source["path_valid_until"], ping_expiry)
            self.number(ping["samples"], "ping samples", positive=True)
            namespace, address = instance["namespace_ip"], instance["instance_ip"]
            outcome = (outcomes.get((namespace, address)) or outcomes.get((namespace, ""))
                       or outcomes.get(("", address)))
            failure = remembered.get(instance["id"])
            if outcome and source.get("path_coverage_complete") is True:
                succeeded = self.number(outcome["succeeded"], "path successes")
                failed = self.number(outcome["failed"], "path failures")
                if succeeded + failed > 0:
                    failure = failed / (succeeded + failed)
            if failure is not None:
                failures[instance["id"]] = failure
            else:
                failure = self.unobserved_failure_rate  # An explicit assumption, not a measured zero.
            source["rtts"][instance["id"]], source["failures"][instance["id"]] = rtt, failure
            result[instance["id"]] = rtt + self.failure_penalty * failure + instance["queue_residual"]
        if None not in memory_key:
            self._failures[memory_key] = failures
        return result

    def make_summary(self, now: float) -> ClusterSummary:
        """Drop CPU, queue, per-source costs and raw windows at the cluster boundary."""
        services = []
        for name, plan in sorted(self._plans.items()):
            instances = []
            for item in plan["instances"]:
                instances.append({key: item[key] for key in (
                    "id", "host_id", "namespace_ip", "instance_ip", "spare")})
            services.append({"service": name, "overflow": plan["overflow"], "instances": instances})
        expiry = min((p["valid_until"] for p in self._plans.values()), default=now + 15)
        return ClusterSummary(epoch=self._epoch, sequence=self._sequence, generated_at=now,
                              valid_until=min(now + 15, expiry), services=services)

    def compatible_external(self, service: str, now: float) -> dict | None:
        """Use only a root decision referring to this still-published summary."""
        update, summary = self._root_update, self._summary
        # Pending observations do not replace the published local plan. A root
        # response remains compatible until that plan's summary version changes.
        if update is None or summary is None or update.valid_until <= now:
            return None
        own_ids = [cluster_id for cluster_id, basis in update.basis.items()
                   if basis == {"epoch": summary.epoch, "sequence": summary.sequence}]
        if len(own_ids) != 1:
            return None
        decision = next((item for item in update.services if item["service"] == service), None)
        if decision is None or any(c["cluster_id"] == own_ids[0] for c in decision["clusters"]):
            return None
        return decision

    def publish_weights(self, now: float) -> None:
        """Publish complete worker snapshots; missing rows remain explicitly unavailable."""
        grouped: dict[str, list[dict]] = {}
        expiries: dict[str, float] = {}
        probes: dict[str, dict[str, dict]] = {}
        for (service, source_ip), source in self._known_sources.items():
            worker_id = source["worker_id"]
            plan = self._plans.get(service)
            row = {"service": service, "service_ip": source["service_ip"],
                   "source_ip": source_ip, "status": "unavailable", "weights": []}
            if plan and plan["valid_until"] > now:
                planned_source = next((s for s in plan["rows"] if s["source_ip"] == source_ip), None)
                if planned_source:
                    external = (self.compatible_external(service, now)
                                if planned_source["overflow"] > 0 else None)
                    row = self.compose_row(plan, planned_source, external)
                    if row["status"] != "unavailable":
                        expiry = plan["valid_until"]
                        if row["status"] in {"capacity", "overload"}:
                            expiry = min(expiry, self._root_update.valid_until)
                        # Only this worker's usable rows can limit its snapshot.
                        expiries[worker_id] = min(expiries.get(worker_id, now + 15), expiry)
            grouped.setdefault(worker_id, []).append(row)
        # Request probes even before a cost row can be solved.
        jobs, workers = self.catalog()
        for source in self._known_sources.values():
            targets = probes.setdefault(source["worker_id"], {})
            for item in jobs.get(source["service"], {}).get("instance_list", []):
                if item.get("worker_id") in workers and item.get("host_ip"):
                    targets[item["host_ip"]] = {"host_ip": item["host_ip"]}
        self._sequence += 1
        # Send an empty complete snapshot once when the final source disappears.
        # This also stops probes left over from the removed application.
        for worker_id in sorted(set(grouped) | self._published_workers):
            self.send_to_worker(worker_id, WorkerUpdate(
                epoch=self._epoch, sequence=self._sequence, generated_at=now,
                valid_until=expiries.get(worker_id, now + 15), rows=grouped.get(worker_id, []),
                probes=list(probes.get(worker_id, {}).values())))
        self._published_workers = set(grouped)
        self._trace.weights(now, self._sequence, self._summary.sequence if self._summary else 0,
                            [row for rows in grouped.values() for row in rows])

    def send_to_worker(self, worker_id: str, update: WorkerUpdate) -> None:
        # Resolve the existing adapter after MQTT initialization, without an
        # import cycle between the receiver module and this algorithm class.
        from interfaces.mqtt_client import mqtt_publish_balancing_update

        # paho publish queues the message; it does not wait for the worker.
        mqtt_publish_balancing_update(worker_id, update)
