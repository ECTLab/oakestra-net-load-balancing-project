from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import time
from unittest.mock import Mock, patch

import pytest

from algorithms.halo import Halo
from algorithms.types import ClusterSummary, RootUpdate, WorkerReport


def report(sequence=1, kind="paths", epoch="worker"):
    now = time.time()
    return WorkerReport(epoch=epoch, sequence=sequence, kind=kind, start=now - 5, end=now)


def test_report_storm_keeps_only_latest_per_producer_and_kind():
    algorithm = Halo()
    baseline = report()
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(lambda sequence: algorithm.on_worker_report(
            "worker", replace(baseline, sequence=sequence)), range(1, 1001)))
    algorithm.on_worker_report("worker", replace(baseline, kind="telemetry"))
    assert len(algorithm._pending) == 2
    assert algorithm._pending[("worker", "paths")][1].sequence == 1000
    assert algorithm._pending[("worker", "telemetry")][1].sequence == 1


def test_duplicate_old_sequence_and_retired_epoch_are_ignored():
    algorithm = Halo()
    first = report(2)
    algorithm.on_worker_report("worker", first)
    algorithm.on_worker_report("worker", replace(first, sequence=1))
    assert algorithm._pending[("worker", "paths")][1].sequence == 2
    algorithm.on_worker_report("worker", replace(first, epoch="restarted", sequence=1))
    algorithm.on_worker_report("worker", replace(first, sequence=99))
    assert algorithm._pending[("worker", "paths")][1].epoch == "restarted"


@pytest.mark.parametrize("patch", [{"start": float("nan")}, {"sequence": True},
                                   {"end": time.time() - 100}, {"kind": "unknown"}])
def test_bad_envelope_does_not_replace_previous_input(patch):
    algorithm = Halo()
    current = report()
    algorithm.on_worker_report("worker", current)
    with pytest.raises(ValueError):
        algorithm.on_worker_report("worker", replace(current, **patch))
    assert algorithm._pending[("worker", "paths")][1] == current


def test_input_arriving_during_solve_discards_old_output():
    algorithm = Halo()
    algorithm.catalog = Mock(return_value=({}, {"worker"}))
    first = report()
    algorithm.on_worker_report("worker", first)
    def build(_):
        algorithm.on_worker_report("worker", replace(first, sequence=2))
        return {}
    algorithm.build_plans = Mock(side_effect=build)
    algorithm.send_to_root = Mock()
    algorithm.tick()
    algorithm.send_to_root.assert_not_called()
    assert algorithm._summary is None
    assert ("worker", "paths") in algorithm._pending


def test_root_callback_composes_without_local_resolve():
    algorithm = Halo()
    algorithm.publish_weights = Mock()
    algorithm.build_plans = Mock()
    now = time.time()
    update = RootUpdate(epoch="root", sequence=1, generated_at=now, valid_until=now + 10)
    algorithm.on_root_update(update)
    algorithm.publish_weights.assert_called_once()
    algorithm.build_plans.assert_not_called()
    algorithm.on_root_update(update)
    algorithm.publish_weights.assert_called_once()  # Duplicate is not a new policy.


def test_malformed_root_shares_are_rejected():
    algorithm = Halo()
    now = time.time()
    with pytest.raises(ValueError):
        algorithm.on_root_update(RootUpdate(epoch="root", sequence=1, generated_at=now,
            valid_until=now + 10, services=[{"service": "web", "mode": "capacity", "clusters": []}]))


def test_measured_windows_to_summary_to_compatible_external_policy():
    algorithm = Halo()
    now = time.time()
    jobs = {"web": {"job_name": "web", "service_ip_list": [{"IpType": "RR", "Address": "10.30.0.1"}],
        "instance_list": [{"instance_number": 1, "worker_id": "destination-worker", "host_ip": "192.0.2.1",
                           "namespace_ip": "10.1.0.1", "instance_ip": "10.2.0.1"}]},
        "client": {"instance_list": [{"worker_id": "source-worker", "namespace_ip": "10.1.1.1"}]}}
    algorithm.catalog = Mock(return_value=(jobs, {"destination-worker", "source-worker"}))
    algorithm.send_to_worker = Mock()
    algorithm.send_to_root = Mock()
    destination = {"service": "web", "instance_number": 1, "allocated_cores": 1,
        "cpu_seconds": 4.5, "processed": 450, "arrivals": 450, "allocation_valid": True,
        "allocation_id": "container-cpu-epoch", "ready": True}
    source = {"service": "web", "source_ip": "10.1.1.1", "service_ip": "10.30.0.1",
        "attempts_started": 600, "succeeded": 600, "failed": 0, "open_start": 0, "open_end": 0, "outcomes": []}
    algorithm.on_worker_report("destination-worker", WorkerReport(kind="telemetry", epoch="destination", sequence=1,
        start=now - 5, end=now, instances=[destination]))
    algorithm.on_worker_report("source-worker", WorkerReport(kind="telemetry", epoch="source", sequence=1,
        start=now - 5, end=now, sources=[source]))
    algorithm.on_worker_report("source-worker", WorkerReport(kind="paths", epoch="network", sequence=1,
        start=now - 5, end=now, paths=[{"host_ip": "192.0.2.1", "rtt_seconds": .001,
                                      "samples": 3, "measured_at": now}]))
    algorithm.tick()
    summary = algorithm.send_to_root.call_args.args[0]
    assert summary.services[0]["overflow"] == pytest.approx(30)
    assert set(summary.services[0]["instances"][0]) == {
        "id", "host_id", "namespace_ip", "instance_ip", "spare"}
    assert algorithm.send_to_worker.call_args.args[1].rows[0]["status"] == "local_fallback"
    decision = {"service": "web", "mode": "capacity", "clusters": [{"cluster_id": "B", "share": 1,
        "instances": [{"id": "web/2/10.2.1.1", "namespace_ip": "10.1.2.1", "instance_ip": "10.2.1.1", "share": 1}]}]}
    update = RootUpdate(epoch="root", sequence=1, generated_at=now, valid_until=now + 10,
        basis={"A": {"epoch": summary.epoch, "sequence": summary.sequence}}, services=[decision])
    # A queued new ping has not replaced the published plan. The matching root
    # reply must remain usable while that next measurement waits for the timer.
    algorithm.on_worker_report("source-worker", WorkerReport(kind="paths", epoch="network", sequence=2,
        start=now - 5, end=now, paths=[{"host_ip": "192.0.2.1", "rtt_seconds": .001,
                                      "samples": 3, "measured_at": now}]))
    algorithm.on_root_update(update)
    row = algorithm.send_to_worker.call_args.args[1].rows[0]
    assert row["status"] == "capacity"
    assert [item["weight"] for item in row["weights"]] == pytest.approx([.75, .25])

    # New local input invalidates the old root basis. Sufficient capacity uses
    # local weights even though that old root decision advertises a remote host.
    source = {**source, "attempts_started": 225, "succeeded": 225}
    algorithm.on_worker_report("source-worker", WorkerReport(kind="telemetry", epoch="source", sequence=2,
        start=now - 5, end=now, sources=[source]))
    algorithm.tick()
    row = algorithm.send_to_worker.call_args.args[1].rows[0]
    assert row["status"] == "local" and len(row["weights"]) == 1 and row["weights"][0]["weight"] == 1


def test_last_source_removal_clears_the_worker_policy_and_probes_once():
    algorithm = Halo()
    algorithm.catalog = Mock(return_value=({}, {"worker"}))
    algorithm.send_to_worker = Mock()
    algorithm._published_workers = {"worker"}
    algorithm.publish_weights(time.time())
    worker, update = algorithm.send_to_worker.call_args.args
    assert worker == "worker" and update.rows == [] and update.probes == []
    algorithm.publish_weights(time.time())
    algorithm.send_to_worker.assert_called_once()


def test_sender_thread_start_failure_releases_ownership():
    algorithm = Halo()
    with patch("algorithms.halo.Thread") as thread:
        thread.return_value.start.side_effect = RuntimeError("thread limit")
        with pytest.raises(RuntimeError, match="thread limit"):
            algorithm.send_to_root(ClusterSummary())
    assert not algorithm._sending_root
