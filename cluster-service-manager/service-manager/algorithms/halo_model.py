"""HALO, cluster level: the formulas.

Where it runs: in the cluster_service_manager container, called by halo.py.
Used for: estimating the capacity of each instance, finding the lowest-cost
split of each source's load, and adding the root's decision to that split.
"""

import math
from copy import deepcopy

from algorithms.halo_checks import HaloChecks


class HaloModel(HaloChecks):
    """Cost model and rate solver of the cluster HALO manager.

    Rates use requests/second, CPU time uses core-seconds, and every delay uses
    seconds. A missing measurement is unavailable, never a measured zero.
    """

    def __init__(self, *, safety_margin: float = 0.1, queue_weight: float = 1.0,
                 failure_penalty: float = 1.0, unobserved_failure_rate: float = 0.0):
        if not 0 < safety_margin < 1:
            raise ValueError("Safety margin must be between zero and one")
        if not math.isfinite(queue_weight) or queue_weight <= 0:
            raise ValueError("Queue weight must be finite and positive")
        if not math.isfinite(failure_penalty) or failure_penalty < 0:
            raise ValueError("Failure penalty must be finite and nonnegative")
        if not math.isfinite(unobserved_failure_rate) or not 0 <= unobserved_failure_rate <= 1:
            raise ValueError("Initial unobserved-path failure rate must be between zero and one")
        self.safety_margin = safety_margin
        self.queue_weight = queue_weight
        self.failure_penalty = failure_penalty
        self.unobserved_failure_rate = unobserved_failure_rate

    def capacity(self, observation: dict, duration: float) -> tuple[float, float]:
        """Estimate mu=N*g/T_cpu from a whole-container measurement window.

        `processed` counts requests that actually finished processing, including
        executed failures. Rejections before execution must not enter that count.
        The runtime must verify the allocated core budget before marking it valid.
        """
        duration = self.number(duration, "window duration", positive=True)
        cores = self.number(observation["allocated_cores"], "allocated cores", positive=True)
        cpu = self.number(observation["cpu_seconds"], "CPU seconds", positive=True)
        processed = self.number(observation["processed"], "processed requests", positive=True)
        if observation.get("allocation_valid") is not True or cpu > cores * duration * 1.02:
            raise ValueError("Unverified or inconsistent container CPU allocation")
        mu = processed * cores / cpu
        if not math.isfinite(mu) or mu <= 0:
            raise ValueError("Invalid capacity estimate")
        return mu, (1.0 - self.safety_margin) * mu

    def queue_residual(self, observation: dict, duration: float, mu: float,
                       usable: float) -> tuple[float, bool]:
        """Use only measured enqueue-to-start time; unavailable queue is omitted.

        The M/M/1 term is a modelling approximation, especially for several cores.
        Subtracting its reference value avoids adding the same queue delay twice.
        """
        starts = observation.get("service_starts")
        queue_time = observation.get("queue_wait_seconds")
        arrivals = observation.get("arrivals")
        if starts is None or queue_time is None or arrivals is None or starts == 0:
            return 0.0, False
        starts = self.number(starts, "service starts", positive=True)
        measured = self.number(queue_time, "queue wait seconds") / starts
        rate = min(self.number(arrivals, "arrivals") / duration, usable)
        reference = rate / (mu * (mu - rate))
        return max(0.0, measured - reference), True

    def marginal(self, rate: float, mu: float, fixed_delay: float) -> float:
        """Extra cost of increasing a destination's assigned request rate.

        This is the derivative of kappa*r^2/(mu-r) + d*r^2 for 0 <= r < mu.
        mu is measured capacity; d is the fixed ping/error/queue correction.
        """
        return (self.queue_weight * rate * (2 * mu - rate) / (mu - rate) ** 2
                + 2 * fixed_delay * rate)

    def rate_at_multiplier(self, multiplier: float, mu: float, fixed_delay: float,
                           limit: float) -> float:
        """Invert the increasing marginal and apply this destination's bound."""
        if limit == 0 or multiplier <= 0:
            return 0.0
        if multiplier >= self.marginal(limit, mu, fixed_delay):
            return limit
        lower, upper = 0.0, limit
        # Always invert the declared marginal, including zero fixed delay. A
        # separate closed form would silently retain an older cost derivative.
        # A fixed iteration count bounds the numerical work of this inversion.
        for _ in range(64):
            middle = (lower + upper) / 2
            if self.marginal(middle, mu, fixed_delay) < multiplier:
                lower = middle
            else:
                upper = middle
        return (lower + upper) / 2

    def solve_rates(self, demand: float, capacities: list[float],
                    limits: list[float], delays: list[float]) -> tuple[list[float], float]:
        """Solve one bounded Lagrange row without an external numerical package.

        Strictly increasing marginals give a unique row optimum. Source rows are
        planned in a fixed order; this is not a claim of a joint global optimum.
        """
        demand = self.number(demand, "local demand")
        if not len(capacities) == len(limits) == len(delays):
            raise ValueError("Destination vectors must have the same length")
        for mu, limit, delay in zip(capacities, limits, delays):
            self.number(mu, "capacity", positive=True)
            self.number(limit, "remaining capacity")
            self.number(delay, "fixed delay")
            if limit >= mu:
                raise ValueError("A safe rate bound must be strictly below capacity")
        total = math.fsum(limits)
        tolerance = 1e-9 * max(1.0, total, demand)
        if demand > total + tolerance:
            raise ValueError("Local demand exceeds its reserved capacity")
        if demand == 0:
            return [0.0] * len(limits), 0.0
        if abs(demand - total) <= tolerance:
            multiplier = max((self.marginal(r, m, d)
                              for r, m, d in zip(limits, capacities, delays)), default=0.0)
            return list(limits), multiplier
        lower = 0.0
        upper = max(self.marginal(r, m, d) for r, m, d in zip(limits, capacities, delays))
        rates = []
        for _ in range(80):
            multiplier = (lower + upper) / 2
            rates = [self.rate_at_multiplier(multiplier, mu, delay, limit)
                     for mu, delay, limit in zip(capacities, delays, limits)]
            if math.fsum(rates) < demand:
                lower = multiplier
            else:
                upper = multiplier
        if abs(math.fsum(rates) - demand) > tolerance:
            raise ArithmeticError("Lagrange solve did not conserve the request rate")
        return rates, (lower + upper) / 2

    def local_plan(self, service: str, sources: list[dict], instances: list[dict]) -> dict:
        """Reserve shared destination capacity once across all sources of a service.

        Each source supplies a complete cost for the same eligible destinations.
        No cross-service background load or histogram objective is introduced.
        """
        instances = sorted(deepcopy(instances), key=lambda item: item["id"])
        sources = sorted(deepcopy(sources), key=lambda item: item["source_ip"])
        ids = [item["id"] for item in instances]
        if len(set(ids)) != len(ids) or len({s["source_ip"] for s in sources}) != len(sources):
            raise ValueError("Repeated source or destination identity")
        usable = [self.number(item["usable"], "usable capacity", positive=True)
                  for item in instances]
        capacities = [self.number(item["mu"], "capacity", positive=True) for item in instances]
        if any(bound >= mu for bound, mu in zip(usable, capacities)):
            raise ValueError("Safety margin is missing")
        total_demand = math.fsum(self.number(s["demand"], "source demand") for s in sources)
        total_capacity = math.fsum(usable)
        eta = 1.0 if total_demand == 0 else min(1.0, total_capacity / total_demand)
        reserved = [0.0] * len(instances)
        rows = []
        for source in sources:
            demand = source["demand"]
            costs = source["delays"]
            if set(costs) != set(ids):
                raise ValueError("A source needs measured costs for every eligible destination")
            limits = [max(0.0, cap - used) for cap, used in zip(usable, reserved)]
            rates, multiplier = self.solve_rates(eta * demand, capacities, limits,
                                                 [costs[key] for key in ids])
            reserved = [used + rate for used, rate in zip(reserved, rates)]
            rows.append({**source, "rates": dict(zip(ids, rates)), "multiplier": multiplier,
                         "local_demand": eta * demand, "overflow": (1 - eta) * demand})
        for instance, used in zip(instances, reserved):
            instance["reserved"] = used
            instance["spare"] = max(0.0, instance["usable"] - used)
        return {"service": service, "eta": eta, "demand": total_demand,
                "overflow": max(0.0, total_demand - total_capacity),
                "instances": instances, "rows": rows}

    @staticmethod
    def equal_host_shares(instances: list[dict]) -> dict[str, float]:
        """Spread temporary excess equally over hosts, then colocated instances."""
        hosts: dict[str, list[str]] = {}
        for instance in instances:
            hosts.setdefault(instance["host_id"], []).append(instance["id"])
        return {key: 1 / (len(hosts) * len(ids))
                for ids in hosts.values() for key in ids}

    def compose_row(self, plan: dict, source: dict, external: dict | None = None) -> dict:
        """Apply local-first gating and multiply the two external capacity shares."""
        demand = source["demand"]
        result = {"service": plan["service"], "service_ip": source["service_ip"],
                  "source_ip": source["source_ip"], "status": "unavailable", "weights": []}
        if demand <= 0:
            # Zero demand fixes every assigned rate at zero, but must not block
            # the next request after an idle window. Keep a local standby row
            # using only this fresh plan's eligible, calibrated capacities.
            total = math.fsum(item["usable"] for item in plan["instances"])
            if total > 0:
                result["status"] = "local"
                result["weights"] = [
                    {**{k: item[k] for k in ("id", "namespace_ip", "instance_ip")},
                     "weight": item["usable"] / total} for item in plan["instances"]]
            return result
        weights = []
        for instance in plan["instances"]:
            rate = source["rates"][instance["id"]]
            weights.append({**{k: instance[k] for k in ("id", "namespace_ip", "instance_ip")},
                            "weight": rate / demand})
        overflow = source["overflow"]
        if overflow > 0:
            if external and external["mode"] in {"capacity", "overload"}:
                for cluster in external["clusters"]:
                    for instance in cluster["instances"]:
                        weights.append({**{k: instance[k] for k in ("id", "namespace_ip", "instance_ip")},
                                        "weight": overflow / demand * cluster["share"] * instance["share"]})
                result["status"] = external["mode"]
            else:
                shares = self.equal_host_shares(plan["instances"])
                if not shares:
                    return result
                for item in weights:
                    item["weight"] += overflow / demand * shares[item["id"]]
                result["status"] = "local_fallback"
        else:
            result["status"] = "local"
        total = math.fsum(w["weight"] for w in weights)
        if not math.isclose(total, 1.0, abs_tol=1e-8):
            raise ArithmeticError("Final weight row does not sum to one")
        # Removes float rounding only: workers reject a weight above one, such as 1 + 2e-16.
        result["weights"] = [{**item, "weight": item["weight"] / total}
                             for item in weights if item["weight"] > 0]
        return result
