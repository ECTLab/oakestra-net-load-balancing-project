"""L3, cluster level: a comparison algorithm, not active by default.

Where it runs: on a cluster host, in comparison tests only. The
cluster_service_manager container runs HALO (see algorithms/__init__.py).
Used for: calculating a weight for each backend every five seconds from its P99,
success rate and load. balancing/l3.go then picks with these weights.

Paper L3 (Middleware 2024), Algorithms 1 and 2, using existing worker DTOs.

This is the paper's P99 algorithm, not the authors' log-normal-mean variant.
No HALO cost or capacity term is mixed into the comparison algorithm.

Paper: https://mostafaei.bitbucket.io/Publications/L3-Middleware24.pdf
Source: https://github.com/oliviermichaelis/l3/tree/ea5e3ea2e559705fbed33b0ed921323fd3732062
See load-balancing-docs/reference-algorithms.md for the paper/source differences.
"""

import logging
import math
import time
import uuid
from copy import deepcopy
from ipaddress import ip_address
from threading import Event, Lock, Thread, current_thread

from algorithms.types import ClusterSummary, RootUpdate, WorkerReport, WorkerUpdate


class L3:
    """One controller per source cluster, observing actual RPCs every five seconds.

    read_metrics() supplies one cluster-aggregated window per service/backend.
    read_routes() supplies (services, local_worker_ids) from existing routes.
    Bind both before start: current Core telemetry does not measure RPC P99.
    """

    def __init__(self, interval_seconds: float = 5.0, *, failure_penalty: float = .6,
                 read_metrics=None, read_routes=None, publish=None):
        """Bind readers/sender and initialize this source cluster's private state."""
        self.interval_seconds = self.number(interval_seconds, "interval", positive=True)
        if self.interval_seconds > 20:
            raise ValueError("L3 interval must not exceed 20 seconds (worker policy TTL is at most 60 seconds)")
        self.failure_penalty = self.number(failure_penalty, "failure penalty", positive=True)
        self.read_metrics = read_metrics
        self.read_routes = read_routes
        self.publish = publish
        self._epoch = "l3:" + uuid.uuid4().hex
        self._sequence = 0
        self._services = {}
        self._last_windows = {}
        self._cycle = Lock()
        self._lifecycle = Lock()
        self._stopped = Event()
        self._thread = None
        self._published_workers = set()

    @staticmethod
    def number(value, name: str, *, positive=False) -> float:
        """Validate one nonnegative numeric input without accepting bool as int."""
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
    def address(value) -> str:
        """Return one validated existing unicast IPv4 route address."""
        if not isinstance(value, str):
            raise ValueError("L3 requires an IPv4 address")
        parsed = ip_address(value)
        if parsed.version != 4 or parsed.is_multicast or parsed.is_unspecified:
            raise ValueError("L3 requires a unicast IPv4 address")
        return str(parsed)

    def start(self) -> None:
        """Start at most one periodic controller thread after readers are bound."""
        if not callable(self.read_metrics) or not callable(self.read_routes):
            raise ValueError("Bind real L3 RPC metrics and existing route readers before start")
        with self._lifecycle:
            if self._thread and self._thread.is_alive():
                return
            self._stopped.clear()
            self._thread = Thread(target=self._run, name="l3-cluster", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Signal this controller's loop to stop; never join its own thread."""
        with self._lifecycle:
            self._stopped.set()
            thread = self._thread
        if thread and thread is not current_thread():
            thread.join(timeout=self.interval_seconds + 1)
        # Readers need bounded I/O timeouts. A blocked reader is not killed;
        # start will not create another thread while that reader is still alive.

    def _run(self) -> None:
        """Schedule cycles independently; log a failed cycle and allow the next."""
        while not self._stopped.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except Exception:
                logging.getLogger("cluster_service_manager").exception("L3 cycle failed")
            self._stopped.wait(max(0, self.interval_seconds - (time.monotonic() - started)))

    @staticmethod
    def _new_average(initial, decay, delta, now):
        """Create one EWMA prior: value, half-life, idle drift and sample time."""
        return {"value": initial, "initial": initial, "decay": decay, "delta": delta, "at": now}

    @staticmethod
    def _average(state, sample, now):
        """Update one EWMA at the sample time; missing latency drifts to its prior."""
        if now < state["at"]:
            raise ValueError("L3 sample time moved backwards")
        if sample is None:
            old, initial, delta = state["value"], state["initial"], state["delta"]
            state["value"] = min(initial, old + delta) if old < initial else max(initial, old - delta)
        else:
            # The paper specifies HALF-LIVES of 5/10 seconds. The upstream
            # repository instead treats those numbers as e-folding constants.
            decay = math.exp(-math.log(2) * (now - state["at"]) / state["decay"])
            state["value"] = sample * (1 - decay) + state["value"] * decay
        state["at"] = now

    def _new_backend(self, now):
        """Create a backend's four independent priors; do not invent a measurement."""
        # Numeric priors match entry.go; the paper's half-life interpretation is
        # applied by _average, rather than the repository's e-folding convention.
        return {"p99": self._new_average(5, 5, .1, now),
                "inflight": self._new_average(100, 5, 1, now),
                "success": self._new_average(1, 10, .01, now),
                "rps": self._new_average(0, 10, 10, now)}

    def backend_weight(self, p99: float, success: float, rps: float, inflight: float) -> float:
        """Paper Eq. (3)-(4): inverse estimated latency; exploration floor one.

        Algorithm 1 line 10 uses p99 when success==0. This unusual boundary is
        retained faithfully; it is not a guarantee of avoiding failed backends.
        """
        p99 = self.number(p99, "P99", positive=True)
        success = self.number(success, "success rate")
        rps = self.number(rps, "RPS")
        inflight = self.number(inflight, "in-flight requests")
        if success > 1:
            raise ValueError("Success rate must not exceed one")
        estimated = p99 if success == 0 else p99 + self.failure_penalty * (1 / success - 1)
        ratio = inflight / rps if rps else 0
        denominator = (1 + ratio) * (1 + ratio) * estimated
        return max(1.0, 1 / denominator)

    @staticmethod
    def adjust_weights(weights: dict, average_rps: float, latest_rps: float) -> dict:
        """Paper Algorithm 2: exponent 1.5, never Go's integer expression 3/2."""
        average_rps = L3.number(average_rps, "average RPS")
        latest_rps = L3.number(latest_rps, "latest RPS")
        result = {key: L3.number(value, "weight", positive=True) for key, value in weights.items()}
        if len(result) <= 1:
            return result
        if latest_rps and not average_rps:
            raise ValueError("Positive latest RPS requires a positive RPS average")
        change = (latest_rps - average_rps) / average_rps if average_rps else 0
        mean = math.fsum(result.values()) / len(result)
        for key, value in result.items():
            if change > 0:
                scale = math.hypot(1, change) ** -3
                value = mean + (value - mean) * scale
            elif value <= mean:
                value *= math.hypot(1, math.sqrt(2) * change) ** -3
            else:
                value = 2 * value - mean - (value - mean) * math.hypot(1, math.sqrt(3) * change) ** -3
            result[key] = max(1.0, value)
        return result

    def _observe(self, services, samples, now):
        """Validate a complete batch before changing live controller state.

        Duplicate windows are never added to an EWMA twice. Missing observer
        output is an error, not a measured idle window or a zero latency.
        """
        if not isinstance(samples, list):
            raise ValueError("L3 observer must return a list of RPC windows")
        observed = {}
        for sample in samples:
            if not isinstance(sample, dict):
                raise ValueError("Invalid L3 RPC observation")
            key = (sample["service"], sample["backend"])
            if key in observed:
                raise ValueError("Duplicate L3 backend observation")
            end = self.number(sample["end"], "window end", positive=True)
            window = self.number(sample["window_seconds"], "window length", positive=True)
            if end > now + 2 or end < now - 3 * self.interval_seconds:
                raise ValueError("L3 RPC window is stale or from the future")
            success = self.number(sample["successes"], "success count")
            failures = self.number(sample["failures"], "failure count")
            inflight = self.number(sample["inflight"], "in-flight gauge")
            if success and sample.get("p99_seconds") is None:
                raise ValueError("Successful RPCs require a measured P99")
            p99 = self.number(sample["p99_seconds"], "P99", positive=True) if success else None
            observed[key] = (end, window, success, failures, inflight, p99)
        states = deepcopy(self._services)
        versions = dict(self._last_windows)
        live_keys = set()
        for service, route in services.items():
            ends = [observed[(service, backend)][0] for backend in route["backends"] if (service, backend) in observed]
            initial_at = min(ends, default=now) - self.interval_seconds
            state = states.setdefault(service, {"rps": self._new_average(0, 10, 10, initial_at),
                                                 "backends": {}, "latest_rps": 0, "end": 0})
            total_rps, common_end, common_window = 0.0, None, None
            for backend in route["backends"]:
                key = (service, backend)
                live_keys.add(key)
                if key not in observed:
                    raise ValueError("Missing real L3 RPC metrics for " + service + "/" + backend)
                end, window, successes, failures, inflight, p99 = observed[key]
                if common_end is not None and common_end != end:
                    raise ValueError("L3 backend windows must share an end time")
                if common_window is not None and common_window != window:
                    raise ValueError("L3 backend windows must have the same duration")
                common_end = end
                common_window = window
                previous_sample = versions.get(key)
                previous = previous_sample[0] if previous_sample is not None else 0
                if end < previous:
                    raise ValueError("Out-of-order L3 RPC window")
                total = successes + failures
                total_rps += total / window
                destination = state["backends"].setdefault(backend, self._new_backend(end - self.interval_seconds))
                if end == previous:
                    if observed[key] != previous_sample:
                        raise ValueError("A repeated L3 window changed its measurements")
                    continue
                self._average(destination["p99"], p99, end)
                self._average(destination["success"], successes / total if total else None, end)
                self._average(destination["rps"], total / window, end)
                self._average(destination["inflight"], inflight, end)
                versions[key] = observed[key]
            if common_end is None:
                raise ValueError("L3 service has no backend")
            if common_end > state["end"]:
                self._average(state["rps"], total_rps, common_end)
                state["latest_rps"], state["end"] = total_rps, common_end
            state["backends"] = {key: value for key, value in state["backends"].items() if key in route["backends"]}
        states = {key: value for key, value in states.items() if key in services}
        return states, {key: value for key, value in versions.items() if key in live_keys}

    def _rows(self, services, states):
        """Convert paper backend weights into existing normalized instance rows."""
        rows = []
        for service, route in sorted(services.items()):
            service_ip = self.address(route["service_ip"])
            state = states[service]
            raw = {backend: self.backend_weight(p99=values["p99"]["value"],
                                                success=values["success"]["value"],
                                                rps=values["rps"]["value"],
                                                inflight=values["inflight"]["value"])
                   for backend, values in state["backends"].items()}
            # TrafficSplit stores integer backend weights. An equivalent local
            # service balances replicas; equal splitting represents that step.
            weights = {key: max(1, int(value)) for key, value in
                       self.adjust_weights(raw, state["rps"]["value"], state["latest_rps"]).items()}
            total = sum(weights.values())
            destinations, seen = [], set()
            for backend, instances in sorted(route["backends"].items()):
                if not isinstance(instances, list) or not instances:
                    raise ValueError("L3 backend must have existing route instances")
                share = weights[backend] / total / len(instances)
                for instance in instances:
                    namespace = self.address(instance["namespace_ip"])
                    address = self.address(instance["instance_ip"])
                    identity = (namespace, address)
                    if identity in seen or not isinstance(instance["id"], str) or not instance["id"]:
                        raise ValueError("Duplicate or invalid L3 destination identity")
                    seen.add(identity)
                    destinations.append({"id": instance["id"], "namespace_ip": namespace,
                                         "instance_ip": address, "weight": share})
            rows.append({"service": service, "service_ip": service_ip, "source_ip": "",
                         "status": "l3", "weights": destinations})
        return rows

    def tick(self) -> None:
        """Coordinate one read/compute/publish cycle through the dedicated methods."""
        if not callable(self.read_metrics) or not callable(self.read_routes):
            raise ValueError("L3 RPC metrics and route readers are not configured")
        if not self._cycle.acquire(blocking=False):
            return
        try:
            services, workers = self.read_routes()
            if not isinstance(services, dict) or not isinstance(workers, set) or any(not isinstance(w, str) or not w for w in workers):
                raise ValueError("Invalid existing L3 route/worker view")
            now = time.time()
            states, versions = self._observe(services, self.read_metrics(), now)
            rows = self._rows(services, states)
            expiry = min([now + 3 * self.interval_seconds] +
                         [state["end"] + 3 * self.interval_seconds for state in states.values()])
            if expiry <= now:
                raise ValueError("L3 metrics expired before publication")
            self._services, self._last_windows = states, versions
            self._sequence += 1
            update = WorkerUpdate(epoch=self._epoch, sequence=self._sequence,
                                  generated_at=now, valid_until=expiry, rows=rows)
            for worker in sorted(workers | self._published_workers):
                self.send_to_worker(worker, deepcopy(update) if worker in workers else WorkerUpdate(
                    epoch=self._epoch, sequence=self._sequence, generated_at=now, valid_until=expiry))
            self._published_workers = set(workers)
        finally:
            self._cycle.release()

    def send_to_worker(self, worker_id: str, update: WorkerUpdate) -> None:
        """Send one completed update through the bound sender or existing MQTT queue."""
        if self.publish is not None:
            self.publish(worker_id, update)
            return
        from interfaces.mqtt_client import mqtt_publish_balancing_update
        mqtt_publish_balancing_update(worker_id, update)

    def on_worker_report(self, worker_id: str, report: WorkerReport) -> None:
        """Preserve the protocol; HALO reports cannot supply L3 successful-RPC P99."""
        # HALO CPU/ping reports have no successful-RPC P99. Use the bound reader.
        return

    def on_root_update(self, update: RootUpdate) -> None:
        """Preserve the protocol; paper L3 has no root optimization step."""
        # Reference L3 has no root optimization stage.
        return

    def send_to_root(self, summary: ClusterSummary) -> None:
        """Preserve the protocol without publishing HALO capacity summaries."""
        # Existing protocol compatibility; do not publish HALO capacity reports.
        return
