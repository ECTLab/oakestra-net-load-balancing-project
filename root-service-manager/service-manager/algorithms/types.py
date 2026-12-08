from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ClusterSummary:
    schema: int = 1
    epoch: str = ""
    sequence: int = 0
    generated_at: float = 0.0
    valid_until: float = 0.0
    services: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class ClusterUpdate:
    schema: int = 1
    epoch: str = ""
    sequence: int = 0
    generated_at: float = 0.0
    valid_until: float = 0.0
    basis: dict = field(default_factory=dict)
    services: list[dict] = field(default_factory=list)


class Algorithm(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def tick(self) -> None: ...

    def on_cluster_report(
        self, cluster: dict, report: ClusterSummary
    ) -> None: ...

    def send_to_cluster(self, cluster: dict, update: ClusterUpdate) -> None: ...
