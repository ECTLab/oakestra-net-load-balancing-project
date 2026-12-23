#!/usr/bin/env python3
"""Check actual Release stdout/stderr/file log transport without restarting services."""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

from lab_config import load_servers

ROOT = Path(__file__).resolve().parents[3]
GUIDE = ROOT / "debug-guide"
OWNED = json.loads((GUIDE / "config/components.json").read_text())
OWNED.update(json.loads((GUIDE / "config/worker-components.json").read_text()))


def check(name):
    c = OWNED[name]
    token = uuid.uuid4().hex
    markers = ["OAK_LOG_STDOUT_" + token, "OAK_LOG_STDERR_" + token]
    logfile = GUIDE / ".runtime" / ("console-check-" + name + ".log")
    logfile.parent.mkdir(parents=True, exist_ok=True)
    output = logfile.open("wb")
    logfile.chmod(0o600)
    console = str(GUIDE / "helpers/linux/console.py")
    process = subprocess.Popen(
        [sys.executable, "-u", console, "follow", name], stdout=output, stderr=output
    )
    try:
        for _ in range(100):
            if "OAK_CONSOLE_READY" in logfile.read_text(errors="replace"):
                break
            if process.poll() is not None:
                raise RuntimeError("Console exited before ready; private log retained")
            time.sleep(0.1)
        else:
            raise RuntimeError("Console did not become ready")
        if c.get("worker"):
            unit = "netmanager" if name == "NetManager" else "nodeengine"
            # A source restore can return while systemd is between daemon PIDs.
            # Start checking the live stream only after a real PID is stable.
            previous = None
            for _ in range(150):
                pid = subprocess.check_output(
                    ["systemctl", "show", unit, "-p", "MainPID", "--value"], text=True
                ).strip()
                available = pid != "0" and all(
                    Path("/proc", pid, "fd", str(fd)).exists() for fd in (1, 2)
                )
                if available and pid == previous:
                    break
                previous = pid if available else None
                time.sleep(0.2)
            else:
                raise RuntimeError("Worker daemon did not become ready for its log check")
        else:
            d = json.loads(subprocess.check_output(["docker", "inspect", name]))[0]
            assert (
                d["State"]["Running"] and d["Config"].get("Labels", {}).get("oak.source") == "true"
            ), "Expected source Release"
            pid = str(d["State"]["Pid"])
        for number, marker in enumerate(markers, 1):
            fd = os.open("/proc/" + pid + "/fd/" + str(number), os.O_WRONLY | os.O_APPEND)
            try:
                os.write(fd, (marker + "\n").encode())
            finally:
                os.close(fd)
        for index, path in enumerate(c.get("log_files", [])):
            marker = "OAK_LOG_FILE_" + token + "_" + str(index)
            markers.append(marker)
            hostfile = Path("/proc", pid, "root") / path.lstrip("/")
            with hostfile.open("a") as stream:
                stream.write(marker + "\n")
        for _ in range(150):
            text = logfile.read_text(errors="replace")
            if all(marker in text for marker in markers):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Log marker missing for " + name + "; private log retained")
        if c.get("worker"):
            after = subprocess.check_output(
                ["systemctl", "show", unit, "-p", "MainPID", "--value"], text=True
            ).strip()
        else:
            after = str(
                json.loads(subprocess.check_output(["docker", "inspect", name]))[0]["State"]["Pid"]
            )
        assert after == pid, "Service restarted during its log check"
    finally:
        subprocess.run([sys.executable, console, "stop", name], check=True)
        process.wait(timeout=15)
        output.close()
    assert process.returncode == 0, "Console did not exit cleanly"
    assert not (
        Path.home() / ".cache/oakestra-debug" / ROOT.name / "consoles" / (name + ".json")
    ).exists()
    print(
        "OAK_LOG_CHECK "
        + json.dumps(
            {
                "component": name,
                "stdout": True,
                "stderr": True,
                "file_logs": len(c.get("log_files", [])),
                "console_stopped_cleanly": True,
                "service_not_restarted": True,
            }
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", nargs="?", choices=OWNED)
    parser.add_argument("--all-local", action="store_true")
    args = parser.parse_args()
    host = next(
        (h for h in load_servers() if h["hostname"].lower() == socket.gethostname().lower()), None
    )
    if not host:
        parser.error("Unknown lab host")
    names = (
        [n for n, c in OWNED.items() if c["role"] == host["role"]]
        if args.all_local
        else [args.component]
    )
    if not names or names == [None]:
        parser.error("Choose a component or --all-local")
    for name in names:
        if OWNED[name]["role"] != host["role"]:
            parser.error("Component does not belong on this host")
        check(name)


if __name__ == "__main__":
    main()
