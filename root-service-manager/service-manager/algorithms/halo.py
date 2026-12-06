from algorithms.types import ClusterSummary, ClusterUpdate


class Halo:
    """Execution point only; the root receives a cluster summary, not worker data."""

    def on_cluster_report(self, cluster_id: str, report: ClusterSummary) -> ClusterUpdate:
        return ClusterUpdate()
