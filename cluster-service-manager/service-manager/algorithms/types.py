from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class WorkerReport:
    """One NodeEngine window; paths-only reports remain accepted during upgrades."""
    schema: int = 1
    kind: str = "telemetry"
    epoch: str = ""
    sequence: int = 0
    start: float = 0.0
    end: float = 0.0
    instances: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    paths: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class ClusterSummary:
    """Only destination identities, remaining capacity and local overflow cross root."""
    schema: int = 1
    epoch: str = ""
    sequence: int = 0
    generated_at: float = 0.0
    valid_until: float = 0.0
    services: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class RootUpdate:
    """Common external shares with the local summary versions used to compute them."""
    schema: int = 1
    epoch: str = ""
    sequence: int = 0
    generated_at: float = 0.0
    valid_until: float = 0.0
    basis: dict = field(default_factory=dict)
    services: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class WorkerUpdate:
    """Complete weight rows for NetManager and probe targets for Core NodeEngine."""
    schema: int = 1
    epoch: str = ""
    sequence: int = 0
    generated_at: float = 0.0
    valid_until: float = 0.0
    rows: list[dict] = field(default_factory=list)
    probes: list[dict] = field(default_factory=list)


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
