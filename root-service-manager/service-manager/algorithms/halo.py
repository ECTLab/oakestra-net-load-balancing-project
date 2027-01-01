"""HALO, root level.

Where it runs: in the root_service_manager container, on one background thread.
A cycle starts when a cluster reports, or after five seconds.
Used for: sharing the load that a cluster cannot serve itself (its overflow)
among the clusters with spare capacity, and sending them the decision.
"""

import atexit
import logging
import math
import time
import uuid
from copy import deepcopy
from dataclasses import asdict
from threading import Event, Lock, Thread

from algorithms.halo_trace import HaloTrace
from algorithms.types import ClusterSummary, ClusterUpdate


class Halo:
    """Distribute overflow using capacity left after each cluster's local plan."""

    def __init__(self, interval_seconds: float = 5.0):
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("Algorithm interval must be a finite positive number")
        self.interval_seconds = interval_seconds
        self._epoch = uuid.uuid4().hex
        self._sequence = 0
        self._stopped = Event()
        self._wake = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        # HTTP receivers only replace pending reports. This class loop owns allocation.
        self._pending: dict[str, tuple[dict, ClusterSummary]] = {}
        self._reports: dict[str, tuple[dict, ClusterSummary]] = {}
        self._streams: dict[str, dict] = {}
        self._published_basis: dict = {}
        self._published_decisions: list[dict] = []
        self._cycle_lock = Lock()
        self._outbox: dict[str, tuple[dict, ClusterUpdate]] = {}
        self._senders: set[str] = set()
        self._trace = HaloTrace()

    @staticmethod
    def number(value, name: str) -> float:
        """Accept finite nonnegative measurements, but never booleans as numbers."""
        if isinstance(value, bool) or not isinstance(value, (float, int)):
            raise ValueError(name + " must be numeric")
        try:
            result = float(value)
        except OverflowError:
            raise ValueError(name + " must be finite and nonnegative") from None
        if not math.isfinite(result) or result < 0:
            raise ValueError(name + " must be finite and nonnegative")
        return result

    @staticmethod
    def equal_host_shares(instances: list[dict]) -> dict[str, float]:
        """Divide temporary excess equally over hosts, then their local replicas."""
        hosts: dict[str, list[str]] = {}
        for instance in instances:
            hosts.setdefault(instance["host_id"], []).append(instance["id"])
        return {key: 1 / (len(hosts) * len(ids))
                for ids in hosts.values() for key in ids}

    def allocate(self, service: str, summaries: dict[str, dict]) -> dict:
        """Allocate reported overflow after every cluster has reserved local load.

        A cluster with positive local overflow cannot also receive external load.
        When capacity runs out, the residual is shared equally across receiving
        clusters, then physical hosts, then colocated instances. That last branch
        buys scaling time; it does not promise queue stability above capacity.
        """
        summaries = deepcopy(summaries)
        overflow = math.fsum(self.number(item["overflow"], "cluster overflow")
                             for item in summaries.values())
        receivers = []
        for cluster_id, summary in sorted(summaries.items()):
            instances = summary["instances"]
            if len({item["id"] for item in instances}) != len(instances):
                raise ValueError("Repeated destination identity")
            for item in instances:
                self.number(item["spare"], "instance spare capacity")
                if not all(isinstance(item.get(key), str) and item[key]
                           for key in ("id", "host_id", "namespace_ip", "instance_ip")):
                    raise ValueError("Incomplete destination identity")
            if summary["overflow"] == 0 and instances:
                receivers.append({"cluster_id": cluster_id, "instances": instances,
                                  "spare": math.fsum(i["spare"] for i in instances)})
        result = {"service": service, "total_overflow": overflow, "mode": "no_overflow",
                  "external_capacity": math.fsum(r["spare"] for r in receivers), "clusters": []}
        if overflow == 0:
            return result
        if not receivers:
            result["mode"] = "no_receiver"
            return result
        available = result["external_capacity"]
        excess = max(0.0, overflow - available)
        result["mode"] = "overload" if excess > 0 else "capacity"
        for receiver in receivers:
            spare = receiver["spare"]
            # Below total capacity these are capacity proportions. Above it,
            # each receiving cluster also takes the same amount of excess.
            target_rate = spare + excess / len(receivers)
            if target_rate == 0:
                continue
            cluster_share = target_rate / (overflow if excess > 0 else available)
            host_shares = self.equal_host_shares(receiver["instances"])
            instances = []
            for item in receiver["instances"]:
                rate = item["spare"] + excess / len(receivers) * host_shares[item["id"]]
                if rate > 0:
                    instances.append({**item, "share": rate / target_rate})
            result["clusters"].append({"cluster_id": receiver["cluster_id"],
                                       "share": cluster_share, "instances": instances})
        if not math.isclose(math.fsum(c["share"] for c in result["clusters"]), 1.0, abs_tol=1e-10):
            raise ArithmeticError("Root cluster shares do not sum to one")
        return result

    def start(self) -> None:
        """Start the single class loop; repeated startup calls are harmless."""
        with self._lock:
            if self._thread is not None:
                return
            self._thread = Thread(target=self._run, name="root-balancing", daemon=True)
            self._thread.start()
            atexit.register(self.stop)

    def stop(self) -> None:
        """Stop and wake the single allocation loop."""
        self._stopped.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stopped.is_set():
            self._wake.wait(self.interval_seconds)
            self._wake.clear()
            if self._stopped.is_set():
                return
            try:
                self.tick()
            except Exception:
                logging.getLogger("root_service_manager").exception(
                    "Balancing cycle failed; keeping existing routes"
                )

    def on_cluster_report(self, cluster: dict, report: ClusterSummary) -> None:
        """Keep the latest summary from this registered cluster for one cycle."""
        if not report.epoch:  # No data in a rolling-upgrade scaffold message.
            return
        now = time.time()
        if (type(report.schema) is not int or report.schema != 1
                or not isinstance(report.services, list) or len(report.services) > 4096
                or not isinstance(report.epoch, str) or not 1 <= len(report.epoch) <= 128
                or isinstance(report.sequence, bool) or not isinstance(report.sequence, int)
                or report.sequence < 1):
            raise ValueError("Invalid HALO summary envelope")
        self.number(report.generated_at, "summary timestamp")
        self.number(report.valid_until, "summary expiry")
        if (report.generated_at > now + 1 or report.valid_until <= now
                or not 0 < report.valid_until - report.generated_at <= 15.1):
            raise ValueError("Expired or future HALO summary; check clock synchronization")
        services = set()
        for service in report.services:
            if set(service) != {"service", "overflow", "instances"} or service["service"] in services:
                raise ValueError("Root accepts only one reduced summary per service")
            services.add(service["service"])
            self.number(service["overflow"], "overflow")
            if not isinstance(service["instances"], list) or len(service["instances"]) > 4096:
                raise ValueError("Invalid summary instance list")
            for instance in service["instances"]:
                if set(instance) != {"id", "host_id", "namespace_ip", "instance_ip", "spare"}:
                    raise ValueError("Raw worker measurements must remain inside the cluster")
                self.number(instance["spare"], "spare capacity")
        with self._lock:
            key = str(cluster["cluster_id"])
            previous = self._streams.get(key, {})
            retired = {key: expiry for key, expiry in previous.get("retired", {}).items() if expiry > now}
            if report.epoch in retired or (previous.get("epoch") == report.epoch
                                           and report.sequence <= previous["sequence"]):
                return
            if previous and report.generated_at < previous["generated_at"]:
                return
            if previous and previous["epoch"] != report.epoch:
                retired[previous["epoch"]] = previous["generated_at"] + 15.1
                if len(retired) > 128:
                    raise ValueError("Too many cluster restarts; inspect the producer")
            self._streams[key] = {"epoch": report.epoch, "sequence": report.sequence,
                                  "generated_at": report.generated_at, "retired": retired}
            self._pending[key] = (deepcopy(cluster), deepcopy(report))
            self._wake.set()

    def tick(self) -> None:
        """Allocate from fresh registered summaries and send one versioned decision."""
        if not self._cycle_lock.acquire(blocking=False):
            return
        try:
            with self._lock:
                reports, self._pending = self._pending, {}
            for cluster, report in reports.values():
                self.process_cluster_report(cluster, report)
            now = time.time()
            live = {key: value for key, value in self._reports.items() if value[1].valid_until > now}
            basis = {key: {"epoch": value[1].epoch, "sequence": value[1].sequence}
                     for key, value in live.items()}
            jobs = self.catalog() if live else {}
            services: dict[str, dict[str, dict]] = {}
            for key, (_, report) in live.items():
                for item in report.services:
                    if self.authorized_summary(key, item, jobs):
                        services.setdefault(item["service"], {})[key] = item
            decisions = []
            for service, summaries in sorted(services.items()):
                required = {str(i["cluster_id"]) for i in jobs.get(service, {}).get("instance_list", [])
                            if i.get("namespace_ip") and i.get("host_ip")}
                if not required.issubset(summaries):
                    decisions.append({"service": service, "mode": "incomplete",
                                      "clusters": [], "total_overflow": 0, "external_capacity": 0})
                else:
                    decisions.append(self.allocate(service, summaries))
            # A route may be removed while the same summaries are still fresh.
            if basis == self._published_basis and decisions == self._published_decisions:
                return
            with self._lock:
                # The basis names the reports used by this decision. New
                # summaries wait for the next cycle instead of cancelling it.
                self._published_basis = basis
                self._published_decisions = decisions
                self._sequence += 1
            expiry = min((r.valid_until for _, r in live.values()), default=now + 15)
            update = ClusterUpdate(epoch=self._epoch, sequence=self._sequence, generated_at=now,
                                   valid_until=expiry, basis=basis, services=decisions)
            for cluster, _ in self._reports.values():
                self.send_to_cluster(cluster, update)
            self._trace.decisions(now, self._sequence, basis, services, decisions)
        finally:
            self._cycle_lock.release()

    def process_cluster_report(self, cluster: dict, report: ClusterSummary) -> None:
        """Store an already validated summary on the allocation loop."""
        self._reports[str(cluster["cluster_id"])] = (cluster, report)

    @staticmethod
    def catalog() -> dict:
        """Read destination identities from the existing root route collection."""
        from interfaces import mongodb_requests

        return {job["job_name"]: job for job in mongodb_requests.mongo_jobs.db.jobs.find()}

    @staticmethod
    def authorized_summary(cluster_id: str, summary: dict, jobs: dict) -> bool:
        """A cluster may advertise only its currently registered destinations."""
        service = summary["service"]
        job = jobs.get(service)
        if job is None:
            return False
        actual = {(service + "/" + str(i["instance_number"]) + "/" + i.get("instance_ip", ""),
                   i.get("namespace_ip"), i.get("instance_ip"), i.get("host_ip"))
                  for i in job.get("instance_list", []) if str(i.get("cluster_id")) == cluster_id}
        proposed = {(i["id"], i["namespace_ip"], i["instance_ip"], i["host_id"])
                    for i in summary["instances"]}
        return len(proposed) == len(summary["instances"]) and proposed.issubset(actual)

    def send_to_cluster(self, cluster: dict, update: ClusterUpdate) -> None:
        """Bound HTTP work to one sender and one pending decision per cluster."""
        key = str(cluster["cluster_id"])
        with self._lock:
            self._outbox[key] = (cluster, update)
            if key in self._senders:
                return
            self._senders.add(key)
        try:
            Thread(target=self.flush_cluster_outbox, args=(key,),
                   name="halo-cluster-sender", daemon=True).start()
        except Exception:
            with self._lock:
                self._senders.discard(key)
            raise

    def flush_cluster_outbox(self, key: str) -> None:
        """Keep HTTP work serial per cluster while replacing stale pending output."""
        while True:
            with self._lock:
                item = self._outbox.pop(key, None)
                if item is None:
                    self._senders.discard(key)
                    return
            cluster, update = item
            try:
                from interfaces import clusters_interface

                clusters_interface.notify_balancing_update(cluster["cluster_address"],
                                                            cluster["cluster_port"], asdict(update))
            except Exception:
                logging.getLogger("root_service_manager").exception("HALO cluster send failed")
