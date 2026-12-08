from threading import Event
import time
from unittest.mock import Mock

import pytest

from algorithms.halo import Halo
from algorithms.types import WorkerReport


def report(sequence=1):
    now = time.time()
    return WorkerReport(epoch="worker-startup", sequence=sequence, start=now - 5, end=now)


def test_tick_coalesces_latest_report_per_worker():
    algorithm = Halo()
    algorithm.process_worker_report = Mock()
    algorithm.send_to_root = Mock()
    first, latest, other = report(1), report(2), report(1)
    algorithm.on_worker_report("first", first)
    algorithm.on_worker_report("first", latest)
    algorithm.on_worker_report("other", other)
    algorithm.process_worker_report.assert_not_called()
    algorithm.tick()
    assert algorithm.process_worker_report.call_args_list == [
        (("first", latest), {}), (("other", other), {})
    ]
    assert algorithm.process_worker_report.call_args_list[0].args[1] is not latest
    algorithm.process_worker_report.reset_mock()
    algorithm.tick()
    algorithm.process_worker_report.assert_not_called()


def test_arrival_during_processing_survives_until_next_tick():
    algorithm = Halo()
    algorithm.send_to_root = Mock()
    first, later = report(1), report(2)
    algorithm.on_worker_report("worker", first)
    algorithm.process_worker_report = Mock(
        side_effect=lambda *_: algorithm.on_worker_report("worker", later)
    )
    algorithm.tick()
    algorithm.process_worker_report = Mock()
    algorithm.tick()
    algorithm.process_worker_report.assert_called_once_with("worker", later)


def test_cluster_sends_one_summary_for_the_whole_cycle():
    algorithm = Halo()
    algorithm.send_to_worker = Mock()
    algorithm.send_to_root = Mock()
    algorithm.build_plans = Mock(return_value={})
    algorithm.catalog = Mock(return_value=({}, {"first", "other"}))
    algorithm.on_worker_report("first", report())
    algorithm.on_worker_report("other", report())
    algorithm.tick()
    assert algorithm.send_to_worker.call_count == 0  # No fabricated weight without a measured source.
    algorithm.send_to_root.assert_called_once()
    algorithm.tick()
    algorithm.send_to_root.assert_called_once()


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
