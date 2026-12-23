#!/usr/bin/env python3
"""Coordinate one worker debug session without replacing installed binaries."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STATE = Path("/run/oakestra-worker-debug.json")
WORKER_LOCK = Path("/run/oakestra-worker-debug.lock")
DROPIN = Path("/run/systemd/system/netmanager.service.d/99-oakestra-vscode-debug.conf")
NETMANAGER_SOCKET = Path("/etc/netmanager/netmanager.sock")
RELEASE_STATE = Path.home() / ".cache/oakestra-debug" / ROOT.name / "worker-release.json"
ATTACH_TIMEOUT = 180
EXIT_GRACE = 5


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def active(service):
    return subprocess.run(["systemctl", "is-active", "--quiet", service]).returncode == 0


def restore(component=None, session_id=None):
    """Restore the named target, or the current owner for internal recovery."""
    if not STATE.exists():
        print("No active worker debug session")
        return
    state = json.loads(STATE.read_text())
    owner = state.get("component") if isinstance(state, dict) else None
    if owner not in ("NetManager", "nodeengined"):
        raise RuntimeError("Invalid worker ownership record; inspect it before recovery")
    if session_id is not None and state.get("session_id") != session_id:
        print("Worker recovery request belongs to a different session")
        return
    if component is not None and owner != component:
        raise RuntimeError(
            f"{component}: the active worker debugger belongs to {owner}; stop it from its own workspace"
        )
    if debug_target_alive(owner):
        raise RuntimeError(f"{owner}: stop the running debugger before restoring the worker")
    if owner == "NetManager":
        run("systemctl", "stop", "nodeengine")
        run("systemctl", "stop", "netmanager")
        DROPIN.unlink(missing_ok=True)
        run("systemctl", "daemon-reload")
    if state["netmanager"]:
        # An abruptly terminated NodeEngine can leave old port mappings in its
        # peer. The runtime removes containers on restart, so reset that peer
        # before NodeEngine registers and creates replacement namespaces.
        run("systemctl", "restart" if owner == "nodeengined" else "start", "netmanager")
    if state["nodeengine"]:
        run("systemctl", "restart", "nodeengine")
    STATE.unlink()
    print("Installed worker services restored; no installed binary was changed")


def session_state(session_id):
    """Read one complete ownership record; an old helper cannot adopt a new run."""
    try:
        state = json.loads(STATE.read_text())
    except FileNotFoundError:
        return None
    if not isinstance(state, dict):
        raise RuntimeError("Invalid worker ownership record; inspect it before recovery")
    return state if state.get("session_id") == session_id else None


def debug_target_alive(component):
    binary = str(ROOT / "debug-guide" / ".runtime" / component)
    for process in Path("/proc").glob("[0-9]*/exe"):
        try:
            if os.readlink(process).removesuffix(" (deleted)") == binary:
                return True
        except OSError:
            continue
    return False


def resume(session_id):
    """Restore an abandoned worker launch even if VS Code skips postDebugTask."""
    state = session_state(session_id)
    if state is None:
        return
    component = state["component"]
    start_peer = component == "NetManager"
    deadline = time.monotonic() + ATTACH_TIMEOUT
    while session_state(session_id) is not None:
        if debug_target_alive(component):
            # Delve can pause the target before its socket exists. A live
            # process renews the deadline even during a long breakpoint.
            deadline = time.monotonic() + EXIT_GRACE
            if start_peer and NETMANAGER_SOCKET.is_socket():
                with WORKER_LOCK.open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    if session_state(session_id) is None:
                        return
                    if debug_target_alive(component):
                        try:
                            run("systemctl", "--no-block", "start", "nodeengine", timeout=10)
                            print(
                                "NodeEngine start requested for the NetManager debugger", flush=True
                            )
                        except (OSError, subprocess.SubprocessError) as error:
                            print(
                                f"Could not start NodeEngine for the debugger: {error}",
                                file=sys.stderr,
                            )
                        start_peer = False
        elif time.monotonic() >= deadline:
            with WORKER_LOCK.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if session_state(session_id) is None:
                    return
                if debug_target_alive(component):
                    continue
                print(f"{component}: debug target absent; restoring worker services", flush=True)
                # Hold ownership until the old follower and services are handled.
                try:
                    run(
                        sys.executable,
                        str(ROOT / "debug-guide/helpers/linux/console.py"),
                        "stop",
                        component,
                        timeout=20,
                    )
                except (OSError, subprocess.SubprocessError) as error:
                    print(
                        f"{component}: could not stop the debug console: {error}", file=sys.stderr
                    )
                if debug_target_alive(component):
                    continue
                restore(component)
            return
        time.sleep(0.5)


def prepare(component, session_id=None):
    if STATE.exists():
        raise RuntimeError("Another worker debug session exists; stop it and run restore first")
    for config in ("/etc/oakestra/conf.json", "/etc/netmanager/netcfg.json"):
        if not Path(config).is_file():
            raise RuntimeError("Not an installed worker: missing " + config)
    if (
        component == "nodeengined"
        and (ROOT / "debug-guide/helpers/linux/migrate-worker-config.py").exists()
    ):
        run(sys.executable, str(ROOT / "debug-guide/helpers/linux/migrate-worker-config.py"))
    state = {
        "component": component,
        "nodeengine": active("nodeengine"),
        "netmanager": active("netmanager"),
        "session_id": session_id or uuid.uuid4().hex,
    }
    if component == "NetManager":
        status = subprocess.run(
            ["systemctl", "is-enabled", "netmanager"], capture_output=True, text=True
        ).stdout.strip()
        if status.startswith("masked"):
            raise RuntimeError("NetManager was already masked; preserve that state and stop")
        if DROPIN.exists():
            raise RuntimeError("A debug drop-in already exists; recover it first")
    temporary = STATE.with_name(STATE.name + "." + state["session_id"] + ".tmp")
    temporary.write_text(json.dumps(state) + "\n")
    temporary.chmod(0o600)
    os.replace(temporary, STATE)
    try:
        RELEASE_STATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        logfile = RELEASE_STATE.parent / "worker-resume.log"
        with logfile.open("ab") as output:
            logfile.chmod(0o600)
            subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "resume",
                    "--session",
                    state["session_id"],
                ],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
            )
        run("systemctl", "stop", "nodeengine")
        if component == "nodeengined" and state["netmanager"]:
            run("systemctl", "restart", "netmanager")
        if component == "NetManager":
            run("systemctl", "stop", "netmanager")
            # NodeEngine unconditionally starts netmanager. A temporary idle
            # unit prevents that from launching a second NetManager binary.
            DROPIN.parent.mkdir(parents=True, exist_ok=True)
            DROPIN.write_text("[Service]\nExecStart=\nExecStart=/bin/sleep infinity\nRestart=no\n")
            run("systemctl", "daemon-reload")
            run("systemctl", "start", "netmanager")
            NETMANAGER_SOCKET.unlink(missing_ok=True)
    except BaseException:
        restore()
        raise
    print(component + ": ready for VS Code launch")


def source_digest(component):
    module = ROOT / ("node-net-manager" if component == "NetManager" else "go_node_engine")
    h = hashlib.sha256()
    for p in sorted(module.rglob("*")):
        if p.is_file() and p.suffix in (".go", ".mod", ".sum", ".h", ".c") and "bin" not in p.parts:
            h.update(str(p.relative_to(module)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def install_cli(component):
    cli = "NetManager" if component == "NetManager" else "NodeEngine"
    binary = ROOT / "debug-guide/.runtime/release" / cli
    if not binary.exists():
        return False
    target = Path("/usr/local/bin") / cli
    content = (
        "#!/usr/bin/env bash\n# Oakestra source development CLI\nexec "
        + shlex.quote(str(binary))
        + ' "$@"\n'
    )
    if target.exists() and target.read_bytes() != content.encode():
        if b"# Oakestra source development CLI" not in target.read_bytes()[:128]:
            backup = Path.home() / ".cache/oakestra-debug" / ROOT.name / ("previous-local-" + cli)
            backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not backup.exists():
                backup.write_bytes(target.read_bytes())
                backup.chmod(0o700)
    target.write_text(content)
    target.chmod(0o755)
    return True


def release(component, ensure=False):
    if STATE.exists():
        # main holds the existing worker lock. Preserve a peer that acquired
        # ownership after ensure_local checked; explicit Release still refuses.
        if ensure and json.loads(STATE.read_text()).get("component") in (
            "NetManager",
            "nodeengined",
        ):
            print(component + ": preserving peer debug session")
            return
        raise RuntimeError(
            "Stop the active worker debugger and run restore before deploying release"
        )
    if (
        component == "nodeengined"
        and (ROOT / "debug-guide/helpers/linux/migrate-worker-config.py").exists()
    ):
        report = json.loads(
            subprocess.check_output(
                [sys.executable, str(ROOT / "debug-guide/helpers/linux/migrate-worker-config.py")]
            )
        )
        if report["changed"]:
            print("Migrated legacy runtime config fields; original config backed up")
            ensure = False
    service = "netmanager" if component == "NetManager" else "nodeengine"
    checksum = source_digest(component)
    saved = json.loads(RELEASE_STATE.read_text()) if RELEASE_STATE.exists() else {}
    if not install_cli(component):
        ensure = False
    if ensure and saved.get(component) == checksum and active(service):
        print(component + ": source release already current")
        return
    run("bash", str(ROOT / "debug-guide/helpers/linux/build-worker.sh"), component, "release")
    install_cli(component)
    binary = ROOT / "debug-guide/.runtime/release" / component
    run("systemctl", "stop", "nodeengine")
    if component == "NetManager":
        run("systemctl", "stop", "netmanager")
    dropin = Path("/etc/systemd/system") / (service + ".service.d/90-oakestra-source.conf")
    dropin.parent.mkdir(parents=True, exist_ok=True)
    dropin.write_text("[Service]\nExecStart=\nExecStart=" + str(binary) + "\n")
    run("systemctl", "daemon-reload")
    if component == "NetManager":
        run("systemctl", "start", "netmanager")
    elif active("netmanager"):
        run("systemctl", "restart", "netmanager")
    run("systemctl", "start", "nodeengine")
    saved[component] = checksum
    RELEASE_STATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    RELEASE_STATE.write_text(json.dumps(saved))
    RELEASE_STATE.chmod(0o600)
    print(component + ": optimized source release running")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["prepare", "restore", "resume", "release", "ensure"])
    p.add_argument("component", nargs="?", choices=["NetManager", "nodeengined"])
    p.add_argument("--session", help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.session and (
        a.action not in ("prepare", "restore", "resume")
        or not re.fullmatch("[a-f0-9]{32}", a.session)
    ):
        p.error("A debug session must be a 32-character hexadecimal identifier")
    if os.geteuid() != 0:
        p.error("Run as root on a worker")
    if a.action == "resume":
        if not a.session:
            p.error("resume requires its prepared session identity")
        resume(a.session)
        return
    with WORKER_LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.action == "restore":
            try:
                restore(a.component, session_id=a.session)
            except (RuntimeError, ValueError) as error:
                p.exit(1, str(error) + "\n")
        elif a.action in ("release", "ensure") and a.component:
            release(a.component, a.action == "ensure")
        elif a.component:
            prepare(a.component, session_id=a.session)
        else:
            p.error("prepare requires a component")


if __name__ == "__main__":
    main()
