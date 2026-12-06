from dataclasses import asdict
from threading import Thread

from algorithms.types import ClusterSummary, RootUpdate, WorkerReport, WorkerUpdate
from interfaces import mongodb_requests, root_service_manager_requests


class Halo:
    """Execution points only; no capacity, cost or weight calculation yet."""

    def on_worker_report(
        self, worker_id: str, report: WorkerReport
    ) -> None:
        self.send_to_worker(worker_id, WorkerUpdate())
        self.send_to_root(ClusterSummary())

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
