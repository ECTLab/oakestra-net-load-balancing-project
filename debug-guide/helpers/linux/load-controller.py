#!/usr/bin/env python3
"""Run one bounded Tsung workload in an owned tmux session; retain private results."""

import argparse
import fcntl
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

CACHE = Path.home() / ".cache/oakestra-debug/tsung"
SESSION = "oakestra-tsung"
ACTIVE = CACHE / "active.json"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def exists():
    return (
        subprocess.run(
            ["tmux", "has-session", "-t", "=" + SESSION],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def state():
    if not ACTIVE.exists():
        raise RuntimeError("No Tsung run has been recorded on this load generator.")
    return json.loads(ACTIVE.read_text())


def stop():
    if not ACTIVE.exists():
        print("No owned Tsung run.")
        return
    record = state()
    code = Path(record["directory"]) / "exit-code"
    interrupted = not code.exists()
    if exists():
        if interrupted:
            subprocess.run(
                ["tsung", "-i", record["controller_id"], "stop"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        subprocess.run(["tmux", "send-keys", "-t", SESSION + ":0.0", "C-c"], check=True)
        time.sleep(1)
        subprocess.run(
            ["tmux", "kill-session", "-t", "=" + SESSION],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    if interrupted:
        code.write_text("130\n")
        (Path(record["directory"]) / "interrupted").touch()
    print("Owned Tsung session stopped; run files retained.")


def start(file, run_id):
    if not shutil.which("tsung") or not shutil.which("tmux"):
        raise RuntimeError(
            "Install Tsung and tmux once with Develop.ps1 -Action Provision on the load generator."
        )
    if exists():
        if ACTIVE.exists() and (Path(state()["directory"]) / "exit-code").exists():
            stop()
        else:
            raise RuntimeError("An owned Tsung run is active. Stop it before starting another.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
        raise ValueError("Invalid run ID")
    directory = CACHE / "runs" / run_id
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (directory / "run.sh").exists():
        raise RuntimeError("Run ID already exists; use a new run ID.")
    text = Path(file).read_text()
    config = ET.fromstring(text)
    if config.tag != "tsung":
        raise ValueError("The workload must be a Tsung XML document.")
    local_clients = config.findall("./clients/client")
    if not local_clients or any(
        c.get("host") != "localhost" or c.get("use_controller_vm") != "true" for c in local_clients
    ):
        raise ValueError(
            "This password-based launcher requires local Tsung clients with use_controller_vm=true."
        )
    dtd = next(
        (
            p
            for p in [
                Path("/usr/local/share/tsung/tsung-1.0.dtd"),
                Path("/usr/share/tsung/tsung-1.0.dtd"),
            ]
            if p.exists()
        ),
        None,
    )
    if dtd is None:
        raise RuntimeError("The installed Tsung DTD was not found.")
    text, declarations = re.subn(
        r'<!DOCTYPE\s+tsung\s+SYSTEM\s+[\'"][^\'"]+[\'"]',
        '<!DOCTYPE tsung SYSTEM "' + str(dtd) + '"',
        text,
        count=1,
    )
    if not declarations:
        text = re.sub(
            r"(?=<tsung(?:\s|>))", '<!DOCTYPE tsung SYSTEM "' + str(dtd) + '">\n', text, count=1
        )
    workload = directory / "workload.xml"
    workload.write_text(text)
    workload.chmod(0o600)
    controller = "oak_" + hashlib.sha256(run_id.encode()).hexdigest()[:16]
    command = shlex.join(
        ["tsung", "-i", controller, "-f", str(workload), "-l", str(directory / "logs"), "start"]
    )
    runner = directory / "run.sh"
    # tmux may have inherited a small soft limit from its first SSH session.
    # Raise only this workload's limit, within the existing system hard limit.
    runner.write_text(
        "#!/usr/bin/env bash\numask 077\n"
        "(\n"
        '  ulimit -Sn "$(ulimit -Hn)" || exit $?\n'
        '  printf "Tsung open-file limit: %s\\n" "$(ulimit -Sn)"\n'
        "  " + command + "\n"
        ") >" + shlex.quote(str(directory / "console.log")) + " 2>&1\n"
        "result=$?\n"
        'printf "%s\\n" "$result" >' + shlex.quote(str(directory / "exit-code")) + "\n"
        "exec sleep infinity\n"
    )
    runner.chmod(0o700)
    record = {
        "run_id": run_id,
        "directory": str(directory),
        "controller_id": controller,
        "started_unix": time.time(),
    }
    ACTIVE.write_text(json.dumps(record))
    ACTIVE.chmod(0o600)
    run("tmux", "new-session", "-d", "-s", SESSION, shlex.join(["bash", str(runner)]))
    time.sleep(2)
    status()


def status():
    record = state()
    directory = Path(record["directory"])
    code = directory / "exit-code"
    summary = {
        "run_id": record["run_id"],
        "tmux_running": exists(),
        "finished": code.exists(),
        "interrupted": (directory / "interrupted").exists(),
        "exit_code": int(code.read_text()) if code.exists() else None,
        "directory": str(directory),
    }
    print(json.dumps(summary), flush=True)
    if (directory / "console.log").exists():
        print("\n".join((directory / "console.log").read_text(errors="replace").splitlines()[-12:]))


def package():
    record = state()
    directory = Path(record["directory"])
    code = directory / "exit-code"
    if not code.exists():
        raise RuntimeError(
            "The run is still active. Wait for completion or stop it before fetching results."
        )
    archive = directory.parent / (record["run_id"] + ".tar.gz")
    run("tar", "-czf", str(archive), "-C", str(directory.parent), directory.name)
    archive.chmod(0o600)
    print(str(archive))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "status", "stop", "package"])
    parser.add_argument("--config")
    parser.add_argument("--run-id")
    args = parser.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (CACHE / "controller.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "start":
            if not args.config or not args.run_id:
                parser.error("start needs --config and --run-id")
            start(args.config, args.run_id)
        elif args.action == "status":
            status()
        elif args.action == "stop":
            stop()
        else:
            package()


if __name__ == "__main__":
    main()
