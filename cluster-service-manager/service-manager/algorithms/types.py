from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class WorkerReport:
    pass


@dataclass(frozen=True)
class ClusterSummary:
    pass


@dataclass(frozen=True)
class RootUpdate:
    pass


@dataclass(frozen=True)
class WorkerUpdate:
    pass


class Algorithm(Protocol):
    def on_worker_report(
        self, worker_id: str, report: WorkerReport
    ) -> tuple[WorkerUpdate, ClusterSummary]: ...

    def on_root_update(self, update: RootUpdate) -> WorkerUpdate: ...
