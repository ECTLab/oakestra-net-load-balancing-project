from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ClusterSummary:
    pass


@dataclass(frozen=True)
class ClusterUpdate:
    pass


class Algorithm(Protocol):
    def on_cluster_report(
        self, cluster_id: str, report: ClusterSummary
    ) -> ClusterUpdate: ...
