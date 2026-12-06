from algorithms.types import ClusterSummary, RootUpdate, WorkerReport, WorkerUpdate


class Halo:
    """Execution points only; no capacity, cost or weight calculation yet."""

    def on_worker_report(
        self, worker_id: str, report: WorkerReport
    ) -> tuple[WorkerUpdate, ClusterSummary]:
        return WorkerUpdate(), ClusterSummary()

    def on_root_update(self, update: RootUpdate) -> WorkerUpdate:
        return WorkerUpdate()
