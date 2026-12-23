"""Private deployment inventory shared by the two development guides."""

import json
import os
from pathlib import Path


def config_path():
    return Path(
        os.environ.get("OAK_LAB_CONFIG", str(Path.home() / ".config/oakestra-debug/inventory.json"))
    )


def load_config():
    path = config_path()
    if not path.is_file():
        raise RuntimeError(
            "Private lab inventory is missing. Run Develop.ps1 -Action Provision for this host."
        )
    data = json.loads(path.read_text())
    servers = data.get("servers", [])
    if not servers or any(
        h.get("role") not in ("root", "cluster", "worker", "loadgen") for h in servers
    ):
        raise RuntimeError(
            "Private inventory requires servers with root, cluster, worker or loadgen roles."
        )
    if len({h["alias"] for h in servers}) != len(servers) or len(
        {h["hostname"].lower() for h in servers}
    ) != len(servers):
        raise RuntimeError("Private inventory aliases and hostnames must be unique.")
    if sum(h["role"] == "root" for h in servers) != 1:
        raise RuntimeError("Private inventory requires exactly one root controller.")
    return data


def load_servers():
    return load_config()["servers"]


def known_hosts_path():
    path = config_path().parent / "known_hosts"
    if not path.is_file():
        raise RuntimeError(
            "Private SSH host keys are missing. Provision this host from Develop.ps1."
        )
    return path
