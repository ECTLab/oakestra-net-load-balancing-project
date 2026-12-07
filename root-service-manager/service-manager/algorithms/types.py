from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ClusterSummary:
    pass


@dataclass(frozen=True)
class ClusterUpdate:
    pass


class Algorithm(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def tick(self) -> None: ...

    def on_cluster_report(
        self, cluster: dict, report: ClusterSummary
    ) -> None: ...

    def send_to_cluster(self, cluster: dict, update: ClusterUpdate) -> None: ...
