from threading import Event
import time
from unittest.mock import Mock

import pytest

from algorithms.halo import Halo
from algorithms.types import ClusterSummary


def summary(sequence=1):
    now = time.time()
    return ClusterSummary(epoch="cluster-startup", sequence=sequence,
                          generated_at=now, valid_until=now + 10)


def test_tick_coalesces_latest_summary_per_cluster():
    algorithm = Halo()
    algorithm.process_cluster_report = Mock()
    cluster = {"cluster_id": "cluster"}
    first, latest = summary(1), summary(2)
    algorithm.on_cluster_report(cluster, first)
    algorithm.on_cluster_report(cluster, latest)
    algorithm.process_cluster_report.assert_not_called()
    algorithm.tick()
    algorithm.process_cluster_report.assert_called_once_with(cluster, latest)
    assert algorithm.process_cluster_report.call_args.args[1] is not latest
    algorithm.process_cluster_report.reset_mock()
    algorithm.tick()
    algorithm.process_cluster_report.assert_not_called()


def test_arrival_during_processing_survives_until_next_tick():
    algorithm = Halo()
    cluster = {"cluster_id": "cluster"}
    first, later = summary(1), summary(2)
    algorithm.on_cluster_report(cluster, first)
    algorithm.process_cluster_report = Mock(
        side_effect=lambda *_: algorithm.on_cluster_report(cluster, later)
    )
    algorithm.tick()
    algorithm.process_cluster_report = Mock()
    algorithm.tick()
    algorithm.process_cluster_report.assert_called_once_with(cluster, later)


def test_timer_is_single_and_recovers_after_a_failed_cycle():
    algorithm = Halo(interval_seconds=0.01)
    reached = Event()
    def cycle():
        if algorithm.tick.call_count == 1:
            raise RuntimeError("cycle failure")
        reached.set()

    algorithm.tick = Mock(side_effect=cycle)
    try:
        algorithm.start()
        thread = algorithm._thread
        algorithm.start()
        assert algorithm._thread is thread
        assert reached.wait(2), "timer stopped after the failed cycle"
    finally:
        algorithm.stop()
        algorithm._thread.join(timeout=2)
    assert not algorithm._thread.is_alive()


@pytest.mark.parametrize("interval", [0, -1, float("nan"), float("inf")])
def test_invalid_interval_is_rejected(interval):
    with pytest.raises(ValueError):
        Halo(interval_seconds=interval)
