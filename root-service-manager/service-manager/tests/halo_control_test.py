from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import time
from unittest.mock import Mock, patch

import pytest

from algorithms.halo import Halo
from algorithms.types import ClusterSummary, ClusterUpdate


def summary(sequence=1):
    now = time.time()
    return ClusterSummary(epoch="cluster", sequence=sequence, generated_at=now, valid_until=now + 10)


def test_cluster_report_storm_coalesces_and_copies_input():
    algorithm = Halo()
    cluster = {"cluster_id": "A"}
    first = summary()
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(lambda sequence: algorithm.on_cluster_report(
            cluster, replace(first, sequence=sequence)), range(1, 1001)))
    assert len(algorithm._pending) == 1
    assert algorithm._pending["A"][1].sequence == 1000
    cluster["cluster_id"] = "mutated"
    assert algorithm._pending["A"][0]["cluster_id"] == "A"


def test_root_expires_summaries_without_another_arrival():
    algorithm = Halo()
    algorithm.catalog = Mock(return_value={})
    algorithm.send_to_cluster = Mock()
    first = summary()
    algorithm.on_cluster_report({"cluster_id": "A"}, first)
    algorithm.tick()
    assert algorithm.send_to_cluster.call_count == 1
    assert "A" in algorithm._published_basis
    algorithm._reports["A"] = (algorithm._reports["A"][0], replace(first, valid_until=time.time() - 1))
    algorithm.tick()
    assert algorithm.send_to_cluster.call_count == 2
    assert algorithm.send_to_cluster.call_args.args[1].basis == {}


def test_root_rejects_raw_worker_data_and_expired_input():
    algorithm = Halo()
    with pytest.raises(ValueError, match="reduced"):
        algorithm.on_cluster_report({"cluster_id": "A"}, replace(summary(), services=[{
            "service": "web", "overflow": 0, "instances": [], "cpu_seconds": 9}]))
    with pytest.raises(ValueError, match="Expired"):
        algorithm.on_cluster_report({"cluster_id": "A"}, replace(summary(), valid_until=time.time() - 1))


def test_summary_may_only_advertise_registered_local_instances():
    jobs = {"web": {"instance_list": [{"instance_number": 1, "instance_ip": "10.2.0.1",
             "namespace_ip": "10.1.0.1", "host_ip": "192.0.2.1", "cluster_id": "A"}]}}
    reduced = {"service": "web", "overflow": 0, "instances": [{"id": "web/1/10.2.0.1",
               "instance_ip": "10.2.0.1", "namespace_ip": "10.1.0.1", "host_id": "192.0.2.1", "spare": 20}]}
    assert Halo.authorized_summary("A", reduced, jobs)
    assert not Halo.authorized_summary("B", reduced, jobs)
    reduced["instances"][0]["namespace_ip"] = "10.1.0.99"
    assert not Halo.authorized_summary("A", reduced, jobs)


def test_sender_thread_start_failure_releases_cluster_ownership():
    algorithm = Halo()
    with patch("algorithms.halo.Thread") as thread:
        thread.return_value.start.side_effect = RuntimeError("thread limit")
        with pytest.raises(RuntimeError, match="thread limit"):
            algorithm.send_to_cluster({"cluster_id": "A"}, ClusterUpdate())
    assert "A" not in algorithm._senders
