import atexit
import logging
import math
from dataclasses import asdict
from threading import Event, Lock, Thread

from algorithms.types import ClusterSummary, ClusterUpdate
from interfaces import clusters_interface


class Halo:
    """Execution point only; the root receives a cluster summary, not worker data."""

    def __init__(self, interval_seconds: float = 5.0):
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("Algorithm interval must be a finite positive number")
        self.interval_seconds = interval_seconds
        self._stopped = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._pending: dict[str, tuple[dict, ClusterSummary]] = {}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = Thread(target=self._run, name="root-balancing", daemon=True)
            self._thread.start()
            atexit.register(self.stop)

    def stop(self) -> None:
        self._stopped.set()

    def _run(self) -> None:
        while not self._stopped.wait(self.interval_seconds):
            try:
                self.tick()
            except Exception:
                logging.getLogger("root_service_manager").exception(
                    "Balancing cycle failed; keeping existing routes"
                )

    def on_cluster_report(self, cluster: dict, report: ClusterSummary) -> None:
        """Keep the latest summary from this registered cluster for one cycle."""
        with self._lock:
            self._pending[cluster["cluster_id"]] = (cluster, report)

    def tick(self) -> None:
        with self._lock:
            reports, self._pending = self._pending, {}
        for cluster, report in reports.values():
            self.process_cluster_report(cluster, report)

    def process_cluster_report(self, cluster: dict, report: ClusterSummary) -> None:
        self.send_to_cluster(cluster, ClusterUpdate())

    def send_to_cluster(self, cluster: dict, update: ClusterUpdate) -> None:
        Thread(
            target=clusters_interface.notify_balancing_update,
            args=(cluster["cluster_address"], cluster["cluster_port"], asdict(update)),
            daemon=True,
        ).start()
