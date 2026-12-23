import math
import time
from ipaddress import ip_address

from algorithms.types import WorkerReport


class HaloChecks:
    """Input checks of the cluster HALO manager.

    A worker report or root decision passes these checks before it can replace
    a stored input, so the solver never sees a malformed or stale value.
    """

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

    @staticmethod
    def check_window(start: float, end: float, now: float, *, future_end: bool = False) -> None:
        # Use the same numeric check as counters: even an oversized integer must
        # be rejected as input, rather than overflowing during math.isfinite.
        start = HaloChecks.number(start, "window start", positive=True)
        end = HaloChecks.number(end, "window end", positive=True)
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
