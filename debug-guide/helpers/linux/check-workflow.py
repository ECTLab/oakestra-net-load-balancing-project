#!/usr/bin/env python3
"""Exercise the F5 prelaunch/console/postDebug commands, then a Release console."""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GUIDE = ROOT / "debug-guide"
OWNED = json.loads((GUIDE / "config/components.json").read_text())
OWNED.update(json.loads((GUIDE / "config/worker-components.json").read_text()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=OWNED)
    a = parser.parse_args()
    c = OWNED[a.component]
    if not (os.environ.get("SSHPASS") or os.environ.get("OAK_SSH_CREDENTIALS")):
        parser.error("Launch with the saved per-IP credentials or an in-memory SSHPASS")
    console = str(GUIDE / "helpers/linux/console.py")
    runner = str(GUIDE / "helpers/linux/lab-run.py")
    process = None
    output = None
    file = GUIDE / ".runtime" / ("workflow-" + a.component + "-" + uuid.uuid4().hex + ".log")
    file.parent.mkdir(parents=True, exist_ok=True)
    restore_debug = False

    def start(mode):
        nonlocal process, output, restore_debug
        output = file.open("wb")
        file.chmod(0o600)
        process = subprocess.Popen(
            [sys.executable, runner, mode, a.component, "--console"], stdout=output, stderr=output
        )
        for _ in range(2400):
            messages = file.read_text(errors="replace")
            if mode == "debug" and f"OAK: {a.component} is ready in debug mode" in messages:
                restore_debug = True
            if "OAK_CONSOLE_READY" in messages:
                return
            if process.poll() is not None:
                raise RuntimeError(
                    "Launch exited before console ready; private workflow log retained"
                )
            time.sleep(0.25)
        raise RuntimeError("Launch did not become ready")

    def release_pid():
        if c.get("worker"):
            unit = "netmanager" if a.component == "NetManager" else "nodeengine"
            pid = subprocess.check_output(
                ["systemctl", "show", unit, "-p", "MainPID", "--value"], text=True
            ).strip()
            assert "/debug-guide/.runtime/release/" in str(Path("/proc", pid, "exe").resolve())
            assert not Path("/run/oakestra-worker-debug.json").exists()
            return pid
        d = json.loads(subprocess.check_output(["docker", "inspect", a.component]))[0]
        assert d["State"]["Running"] and d["Config"].get("Labels", {}).get("oak.source") == "true"
        return str(d["State"]["Pid"])

    try:
        start("debug")
        checker = (
            "check-go.py" if c.get("worker") or c.get("language") == "go" else "check-manager.py"
        )
        subprocess.run(
            [
                sys.executable,
                str(GUIDE / "helpers/linux" / checker),
                a.component,
                "--prepared",
                "--external-restore",
            ],
            check=True,
            stdout=output,
            stderr=output,
        )
        subprocess.run(
            [sys.executable, console, "restore", a.component],
            check=True,
            stdout=output,
            stderr=output,
        )
        restore_debug = False
        process.wait(timeout=15)
        assert process.returncode == 0
        output.close()
        release_pid()
        start("release")
        pid = release_pid()
        marker = "OAK_RELEASE_CONSOLE_" + uuid.uuid4().hex
        fd = os.open("/proc/" + pid + "/fd/1", os.O_WRONLY | os.O_APPEND)
        try:
            os.write(fd, (marker + "\n").encode())
        finally:
            os.close(fd)
        for _ in range(100):
            if marker in file.read_text(errors="replace"):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Release stdout did not reach its console")
        subprocess.run(
            [sys.executable, console, "stop", a.component], check=True, stdout=output, stderr=output
        )
        process.wait(timeout=15)
        assert process.returncode == 0
        assert release_pid() == pid, "Stopping the Release console changed the running service"
        print(
            "OAK_WORKFLOW_CHECK "
            + json.dumps(
                {
                    "component": a.component,
                    "peer_release_preparation": True,
                    "debugger_breakpoints": True,
                    "background_task_ready": True,
                    "post_debug_restored_release": True,
                    "release_console": True,
                    "release_kept_running_after_stop": True,
                }
            ),
            flush=True,
        )
    finally:
        if restore_debug:
            subprocess.run(
                [sys.executable, console, "restore", a.component],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        if process and process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        if output:
            output.close()


if __name__ == "__main__":
    main()
