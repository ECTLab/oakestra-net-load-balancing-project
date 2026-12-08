import math

import pytest

from algorithms.halo import Halo


def instance(key, spare, host=None):
    return {"id": key, "host_id": host or key, "namespace_ip": "10.1.0.1",
            "instance_ip": "10.2.0.1", "spare": spare}


def test_thesis_root_capacity_shares():
    result = Halo().allocate("web", {
        "A": {"overflow": 60, "instances": [instance("A1", 0), instance("A2", 0)]},
        "B": {"overflow": 0, "instances": [instance("B1", 30)]},
        "C": {"overflow": 0, "instances": [instance("C1", 30.99605), instance("C2", 17.00395)]}})
    assert result["mode"] == "capacity"
    assert result["external_capacity"] == pytest.approx(78)
    assert [c["share"] for c in result["clusters"]] == pytest.approx([5 / 13, 8 / 13])
    assert all(c["cluster_id"] != "A" for c in result["clusters"])


def test_excess_is_equal_between_clusters_then_hosts():
    result = Halo().allocate("web", {
        "A": {"overflow": 186, "instances": [instance("A1", 0)]},
        "B": {"overflow": 0, "instances": [instance("B1", 15)]},
        "C": {"overflow": 0, "instances": [instance("C1", 20), instance("C2", 4)]}})
    assert result["mode"] == "overload"
    clusters = result["clusters"]
    assert [c["share"] * 186 for c in clusters] == pytest.approx([88.5, 97.5])
    assert clusters[1]["instances"][0]["share"] * 97.5 == pytest.approx(56.75)
    assert clusters[1]["instances"][1]["share"] * 97.5 == pytest.approx(40.75)


def test_zero_spare_receiver_and_colocated_instances():
    result = Halo().allocate("web", {
        "A": {"overflow": 20, "instances": []},
        "B": {"overflow": 0, "instances": [instance("B1", 0, "host-1"),
                                                instance("B2", 0, "host-1"),
                                                instance("B3", 0, "host-2")]}})
    assert result["mode"] == "overload"
    assert [i["share"] for i in result["clusters"][0]["instances"]] == [.25, .25, .5]


def test_no_receiver_is_explicit():
    assert Halo().allocate("web", {"A": {"overflow": 1, "instances": []}})["mode"] == "no_receiver"
    assert Halo().allocate("web", {"A": {"overflow": 0, "instances": []}})["mode"] == "no_overflow"


@pytest.mark.parametrize("spare", [-1, float("nan"), float("inf"), True])
def test_invalid_spare_is_rejected(spare):
    with pytest.raises(ValueError):
        Halo().allocate("web", {"A": {"overflow": 1, "instances": []},
                                "B": {"overflow": 0, "instances": [instance("B1", spare)]}})
