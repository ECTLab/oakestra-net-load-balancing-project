#!/usr/bin/env python3
"""VS Code prelaunch: prepare releases, preserve peer debuggers, deploy the target."""

import argparse
import fcntl
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from lab_config import known_hosts_path, load_servers

ROOT = Path(__file__).resolve().parents[3]
GUIDE = ROOT / "debug-guide"
INVENTORY = load_servers()
MY_HOST = next(
    (h for h in INVENTORY if h["hostname"].lower() == socket.gethostname().lower()), None
)
PASSWORDS = {}
STOP_REQUESTED = False


class LaunchCancelled(Exception):
    pass


def request_stop(*_):
    global STOP_REQUESTED
    STOP_REQUESTED = True


def check_cancelled():
    if STOP_REQUESTED:
        raise LaunchCancelled()


def manifests():
    result = []
    for file in list(ROOT.parent.glob("*/debug-guide/config/components.json")) + list(
        ROOT.parent.glob("*/debug-guide/config/worker-components.json")
    ):
        for name, c in json.loads(file.read_text()).items():
            result.append((file.parents[2], name, c))
    return sorted(result, key=lambda x: (x[2].get("order", 50), x[1]))


def run(*cmd, abortable=False, **kwargs):
    check_cancelled()
    if "env" not in kwargs:
        env = dict(os.environ)
        env.pop("OAK_SSH_CREDENTIALS", None)
        env.pop("SSHPASS", None)
        kwargs["env"] = env
    # Keep an in-progress service replacement out of the editor task's
    # signal group. Its owner checks for cancellation after the command ends.
    if not abortable:
        return subprocess.run(cmd, check=True, start_new_session=True, **kwargs)
    with subprocess.Popen(cmd, start_new_session=True, **kwargs) as build:
        while not STOP_REQUESTED:
            try:
                status = build.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                continue
            if status:
                raise subprocess.CalledProcessError(status, cmd)
            return
        # Compilation precedes any service change and may be stopped promptly.
        if build.poll() is None:
            try:
                os.killpg(build.pid, signal.SIGTERM)
                build.wait(timeout=1.5)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(build.pid, signal.SIGKILL)
                build.wait(timeout=1.5)
        check_cancelled()


def read_passwords():
    """Task input comes from the Windows UI extension; nothing is saved remotely."""
    raw = os.environ.pop("OAK_SSH_CREDENTIALS", "")
    if not raw:
        return {}
    try:
        values = json.loads(raw)
        if not isinstance(values, dict):
            raise ValueError()
        required = {h["ip"] for h in INVENTORY if h["role"] != "loadgen"}
        if any(not isinstance(values.get(ip), str) or not values[ip] for ip in required):
            raise ValueError()
        return {ip: values[ip] for ip in required}
    except (ValueError, TypeError):
        raise RuntimeError(
            "Saved per-IP passwords are incomplete. Open Develop.ps1 to update them."
        ) from None


def ready(name, c, repo=None):
    url = c.get("health_url")
    if not url:
        return
    for _ in range(120):
        check_cancelled()
        # A peer can enter Debug after ensure_local's first ownership check.
        # Its API may be paused; preserve that session instead of waiting on it.
        if repo is not None and peer_debugger(repo, name, c):
            print(name + ": preserving peer debug session; health wait skipped", flush=True)
            return
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                body = r.read()
                if c.get("requires_root_registration") and not json.loads(body).get(
                    "connected_to_root"
                ):
                    time.sleep(0.5)
                    continue
            return
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise RuntimeError(name + " did not become ready: " + url)


def peer_debugger(repo, name, c):
    """Reuse the existing debug ownership records; never probe a paused API."""
    if c.get("worker"):
        state = Path("/run/oakestra-worker-debug.json")
        if not state.exists():
            return False
        # Wait for an in-progress prepare/restore to finish before reading its
        # ownership record. A paused application does not hold this helper lock.
        with open("/run/oakestra-worker-debug.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            if not state.exists():
                return False
            if json.loads(state.read_text()).get("component") not in ("NetManager", "nodeengined"):
                raise RuntimeError(
                    "Unknown worker debug owner; inspect /run/oakestra-worker-debug.json before restore"
                )
        # Worker preparation deliberately coordinates both paired daemons.
        return True
    state = Path.home() / ".cache/oakestra-debug" / repo.name / name / "state.json"
    if not state.exists():
        return False
    deadline = time.monotonic() + 5
    while True:
        with (state.parent / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            if not state.exists():
                return False
            probe = subprocess.run(["docker", "inspect", name], capture_output=True, text=True)
            current = json.loads(probe.stdout)[0] if probe.returncode == 0 else None
            if (
                current
                and current["State"]["Running"]
                and current["Config"].get("Labels", {}).get("oak.debug") == "true"
            ):
                return True
        # A clean Go debugger can exit before postDebug restores its Release.
        # Release the lock so that cleanup can finish between checks.
        if time.monotonic() >= deadline:
            raise RuntimeError(name + ": interrupted peer debugger; run its restore command first")
        time.sleep(0.15)


def ensure_local(skip=None):
    if not MY_HOST:
        raise RuntimeError("Hostname is absent from the private inventory")
    for repo, name, c in manifests():
        check_cancelled()
        if c["role"] != MY_HOST["role"]:
            continue
        if skip == name and repo == ROOT:
            print(name + ": keep current release until the selected debugger starts", flush=True)
            continue
        if peer_debugger(repo, name, c):
            print(name + ": preserving peer debug session; health wait skipped", flush=True)
            continue
        script = "worker.py" if c.get("worker") else "manager.py"
        run("python3", str(repo / "debug-guide/helpers/linux" / script), "ensure", name)
        ready(name, c, repo)


def ssh(host, arguments):
    password = PASSWORDS.get(host["ip"]) or os.environ.get("SSHPASS")
    if not password:
        raise RuntimeError("Open Develop.ps1 to supply the saved password for " + host["ip"])
    # Password is inherited through the environment, never interpolated into a
    # shell command, written to disk or printed in task output.
    command = shlex.join(arguments)
    env = dict(os.environ, SSHPASS=password)
    env.pop("OAK_SSH_CREDENTIALS", None)
    run(
        "sshpass",
        "-e",
        "ssh",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "PreferredAuthentications=password,keyboard-interactive",
        "-o",
        "PubkeyAuthentication=no",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "UserKnownHostsFile=" + str(known_hosts_path()),
        "root@" + host["ip"],
        command,
        env=env,
    )


def main():
    global PASSWORDS
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["debug", "release", "ensure-local", "plan"])
    p.add_argument("component", nargs="?")
    p.add_argument(
        "--console", action="store_true", help="Follow program/service logs for the VS Code launch"
    )
    p.add_argument("--session", help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.session and (a.action != "debug" or not re.fullmatch("[a-f0-9]{32}", a.session)):
        p.error("A debug session must be a 32-character hexadecimal identifier")
    if a.action != "plan":
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(signum, request_stop)
    if a.console:
        print("OAK_CONSOLE_STARTING", flush=True)
    if not MY_HOST:
        p.error("Open this workspace through Remote SSH on a listed server")
    if a.action == "ensure-local":
        ensure_local()
        return
    owned = json.loads((GUIDE / "config/components.json").read_text())
    owned.update(json.loads((GUIDE / "config/worker-components.json").read_text()))
    if a.component not in owned:
        p.error("Choose a component from this project")
    c = owned[a.component]
    if c["role"] != MY_HOST["role"]:
        p.error("This component belongs on a " + c["role"] + " host")
    if a.action == "plan":
        print(
            json.dumps(
                {
                    "selected": a.component,
                    "host": MY_HOST["alias"],
                    "phases": ["root", "cluster", "worker"],
                    "peer_mode": "preserve tracked debuggers; prepare other source releases",
                    "selected_mode": "debug or release",
                },
                indent=2,
            )
        )
        return
    PASSWORDS = read_passwords()
    if not PASSWORDS and not os.environ.get("SSHPASS"):
        p.error("Open Develop.ps1 to provide saved credentials; no services have been changed")
    # Reject a second owner before building or preparing other components.
    if peer_debugger(ROOT, a.component, c):
        raise RuntimeError(
            a.component + ": a debugger already owns this target; Stop it or run restore first"
        )
    # Reject invalid selected source before preparing/deploying any peers.
    print("OAK: checking selected source before peer preparation", flush=True)
    if c.get("worker"):
        run(
            "bash",
            str(GUIDE / "helpers/linux/build-worker.sh"),
            a.component,
            "release" if a.action == "release" else "debug",
            abortable=True,
        )
    else:
        flags = ["--release"] if a.action == "release" else []
        run(
            "python3",
            str(GUIDE / "helpers/linux/manager.py"),
            "build",
            a.component,
            *flags,
            abortable=True,
        )
    # Root first, then cluster controllers, then workers. A selected component
    # still runs in release during dependency preparation, before it is swapped
    # for its debugger. Already tracked peer debuggers retain their sessions.
    for role in ("root", "cluster", "worker"):
        check_cancelled()
        hosts = [h for h in INVENTORY if h["role"] == role]

        def deploy(host):
            if host["alias"] == MY_HOST["alias"]:
                ensure_local(a.component if a.action == "debug" else None)
            else:
                ssh(host, ["python3", str(GUIDE / "helpers/linux/lab-run.py"), "ensure-local"])

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(deploy, hosts))
    helper = GUIDE / "helpers/linux" / ("worker.py" if c.get("worker") else "manager.py")
    session = ["--session", a.session or uuid.uuid4().hex] if a.action == "debug" else []
    needs_restore = False
    try:
        if session:
            if c.get("worker"):
                run(
                    "bash",
                    str(GUIDE / "helpers/linux/build-worker.sh"),
                    a.component,
                    abortable=True,
                )
            needs_restore = True
            run(
                sys.executable,
                str(helper),
                "prepare" if c.get("worker") else "start",
                a.component,
                *session,
            )
        else:
            run(
                sys.executable,
                str(helper),
                "release" if c.get("worker") else "baseline",
                a.component,
            )
            ready(a.component, c)
        check_cancelled()
        print("OAK: " + a.component + " is ready in " + a.action + " mode", flush=True)
        if a.console:
            PASSWORDS.clear()
            os.environ.pop("SSHPASS", None)
            check_cancelled()
            os.execv(
                sys.executable,
                [
                    sys.executable,
                    str(GUIDE / "helpers/linux/console.py"),
                    "follow",
                    a.component,
                    *session,
                ],
            )
        needs_restore = False
    finally:
        if needs_restore:
            subprocess.run(
                [sys.executable, str(helper), "restore", a.component, *session],
                check=True,
                start_new_session=True,
            )


if __name__ == "__main__":
    try:
        main()
    except LaunchCancelled:
        print("OAK: launch cancelled.", file=sys.stderr)
        sys.exit(130)
    except subprocess.CalledProcessError as exc:
        print(
            "OAK: launch stopped; a build, validation or deployment command failed "
            "(exit " + str(exc.returncode) + "). See the error above.",
            file=sys.stderr,
        )
        sys.exit(1)
    except (RuntimeError, OSError, ValueError) as exc:
        print("OAK: launch stopped: " + str(exc), file=sys.stderr)
        sys.exit(1)
