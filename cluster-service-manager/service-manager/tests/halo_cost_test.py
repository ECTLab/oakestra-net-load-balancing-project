"""Numerical replay of method-example.tex; these fixtures are never live telemetry."""
import math

import pytest

from algorithms.halo import Halo


def instance(key, mu, host=None):
    return {"id": key, "host_id": host or key, "namespace_ip": "10.1.0." + key[-1],
            "instance_ip": "10.2.0." + key[-1], "mu": mu, "usable": 0.9 * mu}


def source(key, demand, delays):
    return {"source_ip": key, "service_ip": "10.30.0.1", "demand": demand, "delays": delays}


@pytest.mark.parametrize("cores,processed,cpu,mu", [(2, 450, 9, 100), (1, 270, 4.5, 60)])
def test_linear_cpu_capacity(cores, processed, cpu, mu):
    assert Halo().capacity({"allocated_cores": cores, "cpu_seconds": cpu,
                            "processed": processed, "allocation_valid": True}, 5) == (mu, mu * .9)


@pytest.mark.parametrize("patch", [{"cpu_seconds": 0}, {"processed": 0},
                                   {"cpu_seconds": float("nan")},
                                   {"allocation_valid": False}, {"cpu_seconds": 12}])
def test_invalid_capacity_is_not_fabricated(patch):
    with pytest.raises(ValueError):
        Halo().capacity({"allocated_cores": 2, "cpu_seconds": 9, "processed": 450,
                         "allocation_valid": True, **patch}, 5)


def test_thesis_local_plans_and_final_rows():
    algorithm = Halo()
    plan = algorithm.local_plan("web", [source("A1", 122.4, {"A1": .001, "A2": .006}),
                                        source("A2", 81.6, {"A1": .006, "A2": .001})],
                                [instance("A1", 100), instance("A2", 60)])
    assert plan["eta"] == pytest.approx(144 / 204)
    assert plan["overflow"] == pytest.approx(60)
    assert list(plan["rows"][0]["rates"].values()) == pytest.approx([54.504863, 31.895137], abs=1e-6)
    assert list(plan["rows"][1]["rates"].values()) == pytest.approx([35.495137, 22.104863], abs=1e-6)
    assert [i["spare"] for i in plan["instances"]] == pytest.approx([0, 0], abs=1e-9)
    external = {"mode": "capacity", "clusters": [
        {"share": 5 / 13, "instances": [{**instance("B1", 100), "share": 1}]},
        {"share": 8 / 13, "instances": [
            {**instance("C1", 100), "share": 30.996050 / 48},
            {**instance("C2", 60), "share": 17.003950 / 48}]}]}
    row = algorithm.compose_row(plan, plan["rows"][0], external)
    assert [item["weight"] for item in row["weights"]] == pytest.approx(
        [.445301, .260581, .113122, .116878, .064117], abs=1e-6)


def test_feasible_row_satisfies_kkt_and_conservation():
    algorithm = Halo()
    for demand in (0.0001, 1, 20, 60, 100, 140, 144):
        rates, multiplier = algorithm.solve_rates(demand, [100, 60], [90, 54], [.001, .006])
        assert math.fsum(rates) == pytest.approx(demand, abs=1e-7)
        for rate, mu, cap, delay in zip(rates, [100, 60], [90, 54], [.001, .006]):
            marginal = algorithm.marginal(rate, mu, delay)
            assert 0 <= rate <= cap
            if 1e-7 < rate < cap - 1e-7:
                assert marginal == pytest.approx(multiplier, abs=1e-7)
            elif rate >= cap - 1e-7:
                assert marginal <= multiplier + 1e-7


def test_equal_host_fallback_is_not_equal_colocated_instance_share():
    algorithm = Halo()
    destinations = [instance("A1", 100, "host-a"), instance("A2", 60, "host-a"),
                    instance("A3", 60, "host-b")]
    assert algorithm.equal_host_shares(destinations) == {"A1": .25, "A2": .25, "A3": .5}
    plan = algorithm.local_plan("web", [source("src", 300, {i["id"]: .001 for i in destinations})], destinations)
    row = algorithm.compose_row(plan, plan["rows"][0])
    assert row["status"] == "local_fallback"
    assert math.fsum(item["weight"] for item in row["weights"]) == pytest.approx(1)


def test_external_only_and_no_destination():
    algorithm = Halo()
    plan = algorithm.local_plan("web", [source("src", 10, {})], [])
    assert plan["eta"] == 0
    assert algorithm.compose_row(plan, plan["rows"][0])["status"] == "unavailable"
    external = {"mode": "capacity", "clusters": [{"share": 1, "instances": [
        {**instance("B1", 100), "share": 1}]}]}
    assert algorithm.compose_row(plan, plan["rows"][0], external)["weights"][0]["weight"] == 1


def test_idle_source_keeps_a_local_standby_row_without_reserving_load():
    algorithm = Halo()
    plan = algorithm.local_plan("web", [source("caller", 0, {"A1": .001, "A2": .006})],
                                [instance("A1", 100), instance("A2", 60)])
    row = algorithm.compose_row(plan, plan["rows"][0])
    assert row["status"] == "local"
    assert [item["weight"] for item in row["weights"]] == pytest.approx([.625, .375])
    assert [item["reserved"] for item in plan["instances"]] == [0, 0]
    assert plan["overflow"] == 0 and plan["eta"] == 1
    empty = algorithm.local_plan("web", [source("caller", 0, {})], [])
    assert algorithm.compose_row(empty, empty["rows"][0])["status"] == "unavailable"


def test_missing_ping_is_not_zero_delay():
    with pytest.raises(ValueError, match="measured costs"):
        Halo().local_plan("web", [source("src", 10, {})], [instance("A1", 100)])


def test_failure_penalty_moves_load_away():
    algorithm = Halo()
    normal, _ = algorithm.solve_rates(50, [100, 100], [90, 90], [.001, .006])
    failing, _ = algorithm.solve_rates(50, [100, 100], [90, 90], [.101, .006])
    assert failing[0] < normal[0]


def test_queue_uses_service_start_cohort_and_marks_unavailable():
    algorithm = Halo()
    assert algorithm.queue_residual({}, 5, 100, 90) == (0, False)
    residual, available = algorithm.queue_residual(
        {"service_starts": 10, "queue_wait_seconds": 1, "arrivals": 250}, 5, 100, 90)
    assert available and residual == pytest.approx(.09)


def test_idle_ready_instance_retains_measured_capacity_in_same_allocation():
    algorithm = Halo()
    identity = {**instance("A1", 100), "worker_id": "worker"}
    active = {"allocated_cores": 1, "cpu_seconds": 4.5, "processed": 450,
              "ready": True, "allocation_valid": True, "allocation_id": "cpu-1"}
    assert algorithm.estimate_instance(identity, active, 5, 1000)["mu"] == 100
    idle = {**active, "processed": 0, "cpu_seconds": 0}
    assert algorithm.estimate_instance(identity, idle, 5, 2000)["mu"] == 100
    assert algorithm.estimate_instance(identity, {**idle, "allocation_id": "cpu-2"}, 5, 2001) is None
