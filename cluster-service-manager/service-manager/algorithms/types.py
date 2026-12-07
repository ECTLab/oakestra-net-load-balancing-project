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
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def tick(self) -> None: ...

    def on_worker_report(
        self, worker_id: str, report: WorkerReport
    ) -> None: ...

    def on_root_update(self, update: RootUpdate) -> None: ...

    def send_to_root(self, summary: ClusterSummary) -> None: ...

    def send_to_worker(self, worker_id: str, update: WorkerUpdate) -> None: ...
