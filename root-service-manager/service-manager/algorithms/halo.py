from dataclasses import asdict
from threading import Thread

from algorithms.types import ClusterSummary, ClusterUpdate
from interfaces import clusters_interface


class Halo:
    """Execution point only; the root receives a cluster summary, not worker data."""

    def on_cluster_report(self, cluster: dict, report: ClusterSummary) -> None:
        self.send_to_cluster(cluster, ClusterUpdate())

    def send_to_cluster(self, cluster: dict, update: ClusterUpdate) -> None:
        Thread(
            target=clusters_interface.notify_balancing_update,
            args=(cluster["cluster_address"], cluster["cluster_port"], asdict(update)),
            daemon=True,
        ).start()
