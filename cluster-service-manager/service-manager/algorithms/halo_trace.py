"""HALO, cluster level: the calculation log.

Where it runs: in the cluster_service_manager container, called by halo.py.
Used for: saving every input and result of each calculation as CSV rows, to
follow an experiment. It is on only while TRACE_DIR exists on the server.
"""

import csv
import logging
from pathlib import Path

TRACE_DIR = Path("/var/log/oakestra/halo")

PLAN_FIELDS = (
    "time", "plan_sequence", "service", "source_ip", "demand_rps", "eta", "local_rps", "overflow_rps",
    "multiplier", "destination", "host_ip", "window_seconds", "processed", "arrivals", "cpu_seconds",
    "allocated_cores", "queue_wait_seconds", "mu_rps", "usable_rps", "rtt_seconds", "failure_ratio",
    "queue_residual_seconds", "fixed_delay_seconds", "rate_rps", "reserved_rps", "spare_rps")
WEIGHT_FIELDS = ("time", "update_sequence", "plan_sequence", "service", "source_ip", "status",
                 "destination", "namespace_ip", "weight")


class HaloTrace:
    """Append rows to one CSV file per table; a full disk never stops balancing."""

    def write(self, name: str, fields: tuple, rows: list[dict]) -> None:
        if not rows or not TRACE_DIR.is_dir():
            return
        try:
            with (TRACE_DIR / name).open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fields)
                if handle.tell() == 0:
                    writer.writeheader()
                writer.writerows(rows)
        except OSError:
            logging.getLogger("cluster_service_manager").exception("HALO trace write failed")

    def plans(self, now: float, sequence: int, plans: dict[str, dict]) -> None:
        """One row per source and local destination of every solved plan."""
        rows = []
        for service, plan in plans.items():
            for source in plan["rows"]:
                for instance in plan["instances"]:
                    key, seen = instance["id"], instance["observation"]
                    rows.append({
                        "time": now, "plan_sequence": sequence, "service": service,
                        "source_ip": source["source_ip"], "demand_rps": source["demand"], "eta": plan["eta"],
                        "local_rps": source["local_demand"], "overflow_rps": source["overflow"],
                        "multiplier": source["multiplier"], "destination": key, "host_ip": instance["host_ip"],
                        "window_seconds": instance["window_seconds"],
                        **{name: seen.get(name) for name in (
                            "processed", "arrivals", "cpu_seconds", "allocated_cores", "queue_wait_seconds")},
                        "mu_rps": instance["mu"], "usable_rps": instance["usable"],
                        "rtt_seconds": source["rtts"][key], "failure_ratio": source["failures"][key],
                        "queue_residual_seconds": instance["queue_residual"],
                        "fixed_delay_seconds": source["delays"][key], "rate_rps": source["rates"][key],
                        "reserved_rps": instance["reserved"], "spare_rps": instance["spare"]})
        self.write("cluster-plan.csv", PLAN_FIELDS, rows)

    def weights(self, now: float, sequence: int, plan_sequence: int, rows: list[dict]) -> None:
        """One row per source and destination of every published worker update."""
        self.write("cluster-weights.csv", WEIGHT_FIELDS, [
            {"time": now, "update_sequence": sequence, "plan_sequence": plan_sequence,
             "service": row["service"], "source_ip": row["source_ip"], "status": row["status"],
             "destination": item.get("id"), "namespace_ip": item.get("namespace_ip"),
             "weight": item.get("weight")}
            for row in rows for item in row["weights"] or [{}]])
