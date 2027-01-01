"""HALO, root level: the calculation log.

Where it runs: in the root_service_manager container, called by halo.py.
Used for: saving every overflow allocation as CSV rows, to follow an
experiment. It is on only while TRACE_DIR exists on the server.
"""

import csv
import logging
from pathlib import Path

TRACE_DIR = Path("/var/log/oakestra/halo")

FIELDS = (
    "time", "decision_sequence", "service", "mode", "total_overflow_rps", "external_capacity_rps",
    "cluster_id", "plan_sequence", "cluster_overflow_rps", "cluster_spare_rps", "cluster_share",
    "destination", "spare_rps", "instance_share", "assigned_rps")


class HaloTrace:
    """Append one row per service, cluster and instance; a full disk never stops balancing."""

    def decisions(self, now: float, sequence: int, basis: dict, services: dict, decisions: list[dict]) -> None:
        if not TRACE_DIR.is_dir():
            return
        rows = []
        for decision in decisions:
            chosen = {cluster["cluster_id"]: cluster for cluster in decision["clusters"]}
            for cluster_id, summary in services[decision["service"]].items():
                cluster = chosen.get(cluster_id, {"share": 0.0, "instances": []})
                shares = {item["id"]: item["share"] for item in cluster["instances"]}
                for item in summary["instances"]:
                    share = shares.get(item["id"], 0.0)
                    rows.append({
                        "time": now, "decision_sequence": sequence, "service": decision["service"],
                        "mode": decision["mode"], "total_overflow_rps": decision["total_overflow"],
                        "external_capacity_rps": decision["external_capacity"], "cluster_id": cluster_id,
                        "plan_sequence": basis[cluster_id]["sequence"],
                        "cluster_overflow_rps": summary["overflow"],
                        "cluster_spare_rps": sum(i["spare"] for i in summary["instances"]),
                        "cluster_share": cluster["share"], "destination": item["id"],
                        "spare_rps": item["spare"], "instance_share": share,
                        "assigned_rps": decision["total_overflow"] * cluster["share"] * share})
        try:
            with (TRACE_DIR / "root-allocation.csv").open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, FIELDS)
                if handle.tell() == 0:
                    writer.writeheader()
                writer.writerows(rows)
        except OSError:
            logging.getLogger("root_service_manager").exception("HALO trace write failed")
