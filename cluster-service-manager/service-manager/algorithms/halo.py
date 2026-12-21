import atexit
import logging
import math
import time
import uuid
from copy import deepcopy
from dataclasses import asdict
from ipaddress import ip_address
from threading import Event, Lock, Thread

from algorithms.types import ClusterSummary, RootUpdate, WorkerReport, WorkerUpdate


class Halo:
    """Local base-cost solver; the root sees only capacity left after this plan.

    Rates use requests/second, CPU time uses core-seconds, and every delay uses
    seconds. A missing measurement is unavailable, never a measured zero.
    """

    def __init__(self, interval_seconds: float = 5.0, *, safety_margin: float = 0.1,
                 queue_weight: float = 1.0, failure_penalty: float = 1.0,
                 unobserved_failure_rate: float = 0.0):
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("Algorithm interval must be a finite positive number")
        self.interval_seconds = interval_seconds
        if not 0 < safety_margin < 1:
            raise ValueError("Safety margin must be between zero and one")
        if not math.isfinite(queue_weight) or queue_weight <= 0:
            raise ValueError("Queue weight must be finite and positive")
        if not math.isfinite(failure_penalty) or failure_penalty < 0:
            raise ValueError("Failure penalty must be finite and nonnegative")
        self.safety_margin = safety_margin
        self.queue_weight = queue_weight
        self.failure_penalty = failure_penalty
        if not math.isfinite(unobserved_failure_rate) or not 0 <= unobserved_failure_rate <= 1:
            raise ValueError("Initial unobserved-path failure rate must be between zero and one")
        self.unobserved_failure_rate = unobserved_failure_rate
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

    @staticmethod
    def number(value, name: str, *, positive: bool = False) -> float:
        """Reject booleans, non-finite values and negative measured quantities."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(name + " must be numeric")
        try:
            result = float(value)
        except OverflowError:
            raise ValueError(name + " is outside its valid range") from None
        if not math.isfinite(result) or result < 0 or (positive and result == 0):
            raise ValueError(name + " is outside its valid range")
        return result

    @staticmethod
    def address(value, name: str) -> None:
        """Require a usable IP string before it becomes a report or policy key."""
        if not isinstance(value, str) or not value:
            raise ValueError(name + " must be an IP address")
        try:
            address = ip_address(value)
        except ValueError:
            raise ValueError(name + " must be an IP address") from None
        if address.is_unspecified or address.is_multicast:
            raise ValueError(name + " must be a unicast address")

    def capacity(self, observation: dict, duration: float) -> tuple[float, float]:
        """Estimate mu=N*g/T_cpu from a whole-container measurement window.

        `processed` counts requests that actually finished processing, including
        executed failures. Rejections before execution must not enter that count.
        The runtime must verify the allocated core budget before marking it valid.
        """
        duration = self.number(duration, "window duration", positive=True)
        cores = self.number(observation["allocated_cores"], "allocated cores", positive=True)
        cpu = self.number(observation["cpu_seconds"], "CPU seconds", positive=True)
        processed = self.number(observation["processed"], "processed requests", positive=True)
        if observation.get("allocation_valid") is not True or cpu > cores * duration * 1.02:
            raise ValueError("Unverified or inconsistent container CPU allocation")
        mu = processed * cores / cpu
        if not math.isfinite(mu) or mu <= 0:
            raise ValueError("Invalid capacity estimate")
        return mu, (1.0 - self.safety_margin) * mu

    def queue_residual(self, observation: dict, duration: float, mu: float,
                       usable: float) -> tuple[float, bool]:
        """Use only measured enqueue-to-start time; unavailable queue is omitted.

        The M/M/1 term is a modelling approximation, especially for several cores.
        Subtracting its reference value avoids adding the same queue delay twice.
        """
        starts = observation.get("service_starts")
        queue_time = observation.get("queue_wait_seconds")
        arrivals = observation.get("arrivals")
        if starts is None or queue_time is None or arrivals is None or starts == 0:
            return 0.0, False
        starts = self.number(starts, "service starts", positive=True)
        measured = self.number(queue_time, "queue wait seconds") / starts
        rate = min(self.number(arrivals, "arrivals") / duration, usable)
        reference = rate / (mu * (mu - rate))
        return max(0.0, measured - reference), True

    def marginal(self, rate: float, mu: float, fixed_delay: float) -> float:
        """Extra cost of increasing a destination's assigned request rate.

        This is the derivative of kappa*r^2/(mu-r) + d*r^2 for 0 <= r < mu.
        mu is measured capacity; d is the fixed ping/error/queue correction.
        """
        return (self.queue_weight * rate * (2 * mu - rate) / (mu - rate) ** 2
                + 2 * fixed_delay * rate)

    def rate_at_multiplier(self, multiplier: float, mu: float, fixed_delay: float,
                           limit: float) -> float:
        """Invert the increasing marginal and apply this destination's bound."""
        if limit == 0 or multiplier <= 0:
            return 0.0
        if multiplier >= self.marginal(limit, mu, fixed_delay):
            return limit
        lower, upper = 0.0, limit
        # Always invert the declared marginal, including zero fixed delay. A
        # separate closed form would silently retain an older cost derivative.
        # A fixed iteration count bounds the numerical work of this inversion.
        for _ in range(64):
            middle = (lower + upper) / 2
            if self.marginal(middle, mu, fixed_delay) < multiplier:
                lower = middle
            else:
                upper = middle
        return (lower + upper) / 2

    def solve_rates(self, demand: float, capacities: list[float],
                    limits: list[float], delays: list[float]) -> tuple[list[float], float]:
        """Solve one bounded Lagrange row without an external numerical package.

        Strictly increasing marginals give a unique row optimum. Source rows are
        planned in a fixed order; this is not a claim of a joint global optimum.
        """
        demand = self.number(demand, "local demand")
        if not len(capacities) == len(limits) == len(delays):
            raise ValueError("Destination vectors must have the same length")
        for mu, limit, delay in zip(capacities, limits, delays):
            self.number(mu, "capacity", positive=True)
            self.number(limit, "remaining capacity")
            self.number(delay, "fixed delay")
            if limit >= mu:
                raise ValueError("A safe rate bound must be strictly below capacity")
        total = math.fsum(limits)
        tolerance = 1e-9 * max(1.0, total, demand)
        if demand > total + tolerance:
            raise ValueError("Local demand exceeds its reserved capacity")
        if demand == 0:
            return [0.0] * len(limits), 0.0
        if abs(demand - total) <= tolerance:
            multiplier = max((self.marginal(r, m, d)
                              for r, m, d in zip(limits, capacities, delays)), default=0.0)
            return list(limits), multiplier
        lower = 0.0
        upper = max(self.marginal(r, m, d) for r, m, d in zip(limits, capacities, delays))
        rates = []
        for _ in range(80):
            multiplier = (lower + upper) / 2
            rates = [self.rate_at_multiplier(multiplier, mu, delay, limit)
                     for mu, delay, limit in zip(capacities, delays, limits)]
            if math.fsum(rates) < demand:
                lower = multiplier
            else:
                upper = multiplier
        if abs(math.fsum(rates) - demand) > tolerance:
            raise ArithmeticError("Lagrange solve did not conserve the request rate")
        return rates, (lower + upper) / 2

    def local_plan(self, service: str, sources: list[dict], instances: list[dict]) -> dict:
        """Reserve shared destination capacity once across all sources of a service.

        Each source supplies a complete cost for the same eligible destinations.
        No cross-service background load or histogram objective is introduced.
        """
        instances = sorted(deepcopy(instances), key=lambda item: item["id"])
        sources = sorted(deepcopy(sources), key=lambda item: item["source_ip"])
        ids = [item["id"] for item in instances]
        if len(set(ids)) != len(ids) or len({s["source_ip"] for s in sources}) != len(sources):
            raise ValueError("Repeated source or destination identity")
        usable = [self.number(item["usable"], "usable capacity", positive=True)
                  for item in instances]
        capacities = [self.number(item["mu"], "capacity", positive=True) for item in instances]
        if any(bound >= mu for bound, mu in zip(usable, capacities)):
            raise ValueError("Safety margin is missing")
        total_demand = math.fsum(self.number(s["demand"], "source demand") for s in sources)
        total_capacity = math.fsum(usable)
        eta = 1.0 if total_demand == 0 else min(1.0, total_capacity / total_demand)
        reserved = [0.0] * len(instances)
        rows = []
        for source in sources:
            demand = source["demand"]
            costs = source["delays"]
            if set(costs) != set(ids):
                raise ValueError("A source needs measured costs for every eligible destination")
            limits = [max(0.0, cap - used) for cap, used in zip(usable, reserved)]
            rates, multiplier = self.solve_rates(eta * demand, capacities, limits,
                                                 [costs[key] for key in ids])
            reserved = [used + rate for used, rate in zip(reserved, rates)]
            rows.append({**source, "rates": dict(zip(ids, rates)), "multiplier": multiplier,
                         "local_demand": eta * demand, "overflow": (1 - eta) * demand})
        for instance, used in zip(instances, reserved):
            instance["reserved"] = used
            instance["spare"] = max(0.0, instance["usable"] - used)
        return {"service": service, "eta": eta, "demand": total_demand,
                "overflow": max(0.0, total_demand - total_capacity),
                "instances": instances, "rows": rows}

    @staticmethod
    def equal_host_shares(instances: list[dict]) -> dict[str, float]:
        """Spread temporary excess equally over hosts, then colocated instances."""
        hosts: dict[str, list[str]] = {}
        for instance in instances:
            hosts.setdefault(instance["host_id"], []).append(instance["id"])
        return {key: 1 / (len(hosts) * len(ids))
                for ids in hosts.values() for key in ids}

    def compose_row(self, plan: dict, source: dict, external: dict | None = None) -> dict:
        """Apply local-first gating and multiply the two external capacity shares."""
        demand = source["demand"]
        result = {"service": plan["service"], "service_ip": source["service_ip"],
                  "source_ip": source["source_ip"], "status": "unavailable", "weights": []}
        if demand <= 0:
            # Zero demand fixes every assigned rate at zero, but must not block
            # the next request after an idle window. Keep a local standby row
            # using only this fresh plan's eligible, calibrated capacities.
            total = math.fsum(item["usable"] for item in plan["instances"])
            if total > 0:
                result["status"] = "local"
                result["weights"] = [
                    {**{k: item[k] for k in ("id", "namespace_ip", "instance_ip")},
                     "weight": item["usable"] / total} for item in plan["instances"]]
            return result
        weights = []
        for instance in plan["instances"]:
            rate = source["rates"][instance["id"]]
            weights.append({**{k: instance[k] for k in ("id", "namespace_ip", "instance_ip")},
                            "weight": rate / demand})
        overflow = source["overflow"]
        if overflow > 0:
            if external and external["mode"] in {"capacity", "overload"}:
                for cluster in external["clusters"]:
                    for instance in cluster["instances"]:
                        weights.append({**{k: instance[k] for k in ("id", "namespace_ip", "instance_ip")},
                                        "weight": overflow / demand * cluster["share"] * instance["share"]})
                result["status"] = external["mode"]
            else:
                shares = self.equal_host_shares(plan["instances"])
                if not shares:
                    return result
                for item in weights:
                    item["weight"] += overflow / demand * shares[item["id"]]
                result["status"] = "local_fallback"
        else:
            result["status"] = "local"
        total = math.fsum(w["weight"] for w in weights)
        if not math.isclose(total, 1.0, abs_tol=1e-8):
            raise ArithmeticError("Final weight row does not sum to one")
        # Removes float rounding only: workers reject a weight above one, such as 1 + 2e-16.
        result["weights"] = [{**item, "weight": item["weight"] / total}
                             for item in weights if item["weight"] > 0]
        return result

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
    def check_window(start: float, end: float, now: float, *, future_end: bool = False) -> None:
        # Use the same numeric check as counters: even an oversized integer must
        # be rejected as input, rather than overflowing during math.isfinite.
        start = Halo.number(start, "window start", positive=True)
        end = Halo.number(end, "window end", positive=True)
        if (not 0 < end - start <= 3600
                or start > now + 1 or (not future_end and end > now + 1)
                or end < now - 15):
            raise ValueError("Invalid, future or stale HALO window; check clock synchronization")

    @staticmethod
    def accept_stream(previous: dict | None, epoch: str, sequence: int, end: float) -> dict | None:
        """Order one producer stream without sorting opaque epoch identifiers."""
        if not isinstance(epoch, str) or not 1 <= len(epoch) <= 128:
            raise ValueError("Invalid stream epoch")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise ValueError("Invalid stream sequence")
        previous = previous or {}
        now = time.time()
        retired = {key: expiry for key, expiry in previous.get("retired", {}).items() if expiry > now}
        if epoch in retired:
            return None
        if previous.get("epoch") == epoch:
            if sequence <= previous["sequence"] or end < previous["end"]:
                return None
        elif previous:
            if end < previous["end"]:
                return None
            # A new startup epoch activates only with a fresh, non-older window.
            retired[previous["epoch"]] = previous["end"] + 15
            if len(retired) > 128:
                raise ValueError("Too many stream restarts; inspect the producer")
        return {"epoch": epoch, "sequence": sequence, "end": end, "retired": retired}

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
                "estimate_expires": now + 15, "calibrated_at": estimate["calibrated_at"]}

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

    def validate_attempts(self, observation: dict) -> None:
        """Check terminal outcomes against started and still-open attempts."""
        fields = ("attempts_started", "succeeded", "failed", "open_start", "open_end")
        for key in fields:
            value = self.number(observation[key], key)
            if not value.is_integer():
                raise ValueError("Request counts must be integers")
        if (observation["open_end"] != observation["open_start"] + observation["attempts_started"]
                - observation["succeeded"] - observation["failed"]):
            raise ValueError("Request accounting does not conserve outstanding attempts")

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
            result[instance["id"]] = rtt + self.failure_penalty * failure + instance["queue_residual"]
        if None not in memory_key:
            self._failures[memory_key] = failures
        return result

    def validate_payload(self, report: WorkerReport, now: float) -> None:
        """Reject malformed counters before they can replace a valid stream input."""
        destinations, sources, hosts = set(), set(), set()
        # Destination counts already include requests from every sender.
        for item in report.instances:
            if not isinstance(item, dict) or not isinstance(item.get("service"), str) or not item["service"]:
                raise ValueError("Invalid destination record")
            for key in ("instance_number", "processed", "arrivals"):
                if not self.number(item[key], key).is_integer():
                    raise ValueError("Destination counts must be integers")
            self.number(item["cpu_seconds"], "CPU seconds")
            self.number(item["allocated_cores"], "allocated cores", positive=True)
            if not isinstance(item.get("ready"), bool) or not isinstance(item.get("allocation_valid"), bool):
                raise ValueError("Readiness/allocation flags must be explicit booleans")
            duration = item.get("window_seconds", report.end - report.start)
            if not 0 < self.number(duration, "window duration") <= 3600:
                raise ValueError("Invalid destination window")
            identity = (item["service"], item["instance_number"])
            if identity in destinations:
                raise ValueError("Repeated destination measurement")
            destinations.add(identity)
            starts, wait = item.get("service_starts"), item.get("queue_wait_seconds")
            if (starts is None) != (wait is None):
                raise ValueError("Queue wait and its start count must be supplied together")
            if starts is not None:
                if not self.number(starts, "service starts").is_integer():
                    raise ValueError("Service starts must be an integer")
                self.number(wait, "queue wait seconds")
        # Source counts describe starts, terminal outcomes and open attempts.
        for item in report.sources:
            if not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key]
                    for key in ("service", "service_ip", "source_ip")):
                raise ValueError("Invalid source identity")
            self.validate_attempts(item)
            self.address(item["service_ip"], "service IP")
            self.address(item["source_ip"], "source IP")
            identity = (item["service"], item["service_ip"], item["source_ip"])
            if identity in sources:
                raise ValueError("Repeated source measurement")
            sources.add(identity)
            if not 0 < self.number(item.get("window_seconds", report.end - report.start), "source window") <= 3600:
                raise ValueError("Invalid source duration")
            outcomes = item.get("outcomes", [])
            if not isinstance(outcomes, list) or len(outcomes) > 4096:
                raise ValueError("Invalid path outcome collection")
            identities = set()
            for outcome in outcomes:
                if not isinstance(outcome, dict):
                    raise ValueError("Invalid path outcome record")
                identity = outcome.get("namespace_ip") or outcome.get("instance_ip")
                self.address(identity, "path destination")
                if outcome.get("namespace_ip") and outcome.get("instance_ip"):
                    self.address(outcome["instance_ip"], "path instance address")
                if identity in identities:
                    raise ValueError("Repeated path outcome")
                identities.add(identity)
                for key in ("succeeded", "failed"):
                    if not self.number(outcome[key], key).is_integer():
                        raise ValueError("Path outcomes must be integer counts")
        # Host RTT keeps its own measurement time and lease.
        for item in report.paths:
            if not isinstance(item, dict):
                raise ValueError("Invalid ping record")
            self.address(item["host_ip"], "ping host")
            if item["host_ip"] in hosts:
                raise ValueError("Repeated ping host")
            hosts.add(item["host_ip"])
            self.number(item["rtt_seconds"], "RTT")
            if not self.number(item["samples"], "probe samples", positive=True).is_integer():
                raise ValueError("Probe samples must be an integer")
            timestamp = self.number(item["measured_at"], "probe timestamp", positive=True)
            if timestamp > now + 1:
                raise ValueError("Future ping observation")
            if "valid_until" in item and self.number(item["valid_until"], "ping expiry") <= timestamp:
                raise ValueError("Invalid ping observation lease")

    def validate_decisions(self, decisions: list[dict]) -> None:
        """Reject incomplete external rows before replacing the current root input."""
        seen = set()
        for decision in decisions:
            if not isinstance(decision, dict):
                raise ValueError("Invalid root service decision")
            service = decision["service"]
            if not isinstance(service, str) or not service or service in seen:
                raise ValueError("Invalid or repeated root service")
            seen.add(service)
            clusters = decision["clusters"]
            if not isinstance(clusters, list) or len(clusters) > 4096:
                raise ValueError("Invalid cluster-share collection")
            if decision["mode"] not in {"capacity", "overload"}:
                if decision["mode"] not in {"no_receiver", "no_overflow", "incomplete"} or clusters:
                    raise ValueError("Invalid root decision mode")
                continue
            cluster_ids, instance_ids, namespaces = set(), set(), set()
            for cluster in clusters:
                if not isinstance(cluster, dict):
                    raise ValueError("Invalid receiving cluster record")
                cluster_id = cluster["cluster_id"]
                if not isinstance(cluster_id, str) or not cluster_id or cluster_id in cluster_ids:
                    raise ValueError("Repeated receiving cluster")
                cluster_ids.add(cluster_id)
                self.number(cluster["share"], "cluster share", positive=True)
                instances = cluster["instances"]
                if not isinstance(instances, list) or not 1 <= len(instances) <= 4096:
                    raise ValueError("Invalid external instance collection")
                for item in instances:
                    if not isinstance(item, dict):
                        raise ValueError("Invalid external instance record")
                    identity = item["id"]
                    if not isinstance(identity, str) or not identity or identity in instance_ids:
                        raise ValueError("Repeated external instance")
                    instance_ids.add(identity)
                    self.address(item["instance_ip"], "external instance IP")
                    self.address(item["namespace_ip"], "external namespace IP")
                    if item["namespace_ip"] in namespaces:
                        raise ValueError("External instances reuse a namespace IP")
                    namespaces.add(item["namespace_ip"])
                    self.number(item["share"], "instance share", positive=True)
                if not math.isclose(math.fsum(i["share"] for i in instances), 1, abs_tol=1e-8):
                    raise ValueError("External instance shares do not sum to one")
            if not math.isclose(math.fsum(c["share"] for c in clusters), 1, abs_tol=1e-8):
                raise ValueError("Root cluster shares do not sum to one")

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

    def send_to_worker(self, worker_id: str, update: WorkerUpdate) -> None:
        # Resolve the existing adapter after MQTT initialization, without an
        # import cycle between the receiver module and this algorithm class.
        from interfaces.mqtt_client import mqtt_publish_balancing_update

        # paho publish queues the message; it does not wait for the worker.
        mqtt_publish_balancing_update(worker_id, update)
