import atexit
import logging
import math
from dataclasses import asdict
from threading import Event, Lock, Thread

from algorithms.types import ClusterSummary, RootUpdate, WorkerReport, WorkerUpdate
from interfaces import mongodb_requests, root_service_manager_requests


class Halo:
    """Execution points only; no capacity, cost or weight calculation yet."""

    def __init__(self, interval_seconds: float = 5.0):
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("Algorithm interval must be a finite positive number")
        self.interval_seconds = interval_seconds
        self._stopped = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._pending: dict[str, WorkerReport] = {}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = Thread(target=self._run, name="cluster-balancing", daemon=True)
            self._thread.start()
            atexit.register(self.stop)

    def stop(self) -> None:
        self._stopped.set()

    def _run(self) -> None:
        while not self._stopped.wait(self.interval_seconds):
            try:
                self.tick()
            except Exception:
                logging.getLogger("cluster_service_manager").exception(
                    "Balancing cycle failed; keeping existing routes"
                )

    def on_worker_report(
        self, worker_id: str, report: WorkerReport
    ) -> None:
        """Keep the latest input from this worker for the next local cycle."""
        with self._lock:
            self._pending[worker_id] = report

    def tick(self) -> None:
        with self._lock:
            reports, self._pending = self._pending, {}
        for worker_id, report in reports.items():
            self.process_worker_report(worker_id, report)
        if reports:
            self.send_to_root(ClusterSummary())

    def process_worker_report(self, worker_id: str, report: WorkerReport) -> None:
        self.send_to_worker(worker_id, WorkerUpdate())

    def on_root_update(self, update: RootUpdate) -> None:
        for worker_id in mongodb_requests.mongo_get_node_ids():
            self.send_to_worker(worker_id, WorkerUpdate())

    def send_to_root(self, summary: ClusterSummary) -> None:
        Thread(
            target=root_service_manager_requests.root_balancing_report,
            args=(asdict(summary),),
            daemon=True,
        ).start()

    def send_to_worker(self, worker_id: str, update: WorkerUpdate) -> None:
        # Resolve the existing adapter after MQTT initialization, without an
        # import cycle between the receiver module and this algorithm class.
        from interfaces.mqtt_client import mqtt_publish_balancing_update

        # paho publish queues the message; it does not wait for the worker.
        mqtt_publish_balancing_update(worker_id, update)
