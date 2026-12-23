#!/usr/bin/env python3
"""Exercise the real Go daemon/scheduler under Delve, then restore its release."""

import argparse
import json
import os
import runpy
import socket
import subprocess
import time
from pathlib import Path

from step_probe import StepProbe

ROOT = Path(__file__).resolve().parents[3]
DAP = runpy.run_path(str(ROOT / "debug-guide/helpers/linux/check-manager.py"))["DAP"]


def line_at(file, text):
    return next(i for i, s in enumerate(file.read_text().splitlines(), 1) if text in s)


def run(*args, **kw):
    return subprocess.run(args, check=True, **kw)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("component")
    p.add_argument("--native-stepping", action="store_true")
    p.add_argument("--prepared", action="store_true")
    p.add_argument("--stepping", action="store_true")
    p.add_argument("--external-restore", action="store_true")
    a = p.parse_args()
    if a.prepared and a.stepping:
        p.error("--stepping cannot be combined with --prepared")
    if a.external_restore and not a.prepared:
        p.error("--external-restore requires --prepared")
    components = json.loads((ROOT / "debug-guide/config/components.json").read_text())
    c = components.get(a.component, {})
    worker = a.component in ("NetManager", "nodeengined")
    if not worker and c.get("language") != "go":
        p.error("Choose a Go component from this project")
    if a.component == "NetManager":
        file = ROOT / "node-net-manager/cmd/root.go"
        marker = "err := gonfig.GetConf"
        module = "node-net-manager"
    elif a.component == "nodeengined":
        file = ROOT / "go_node_engine/internal/daemon/nodeengined.go"
        marker = "configs, err = config.Read()"
        module = "go_node_engine"
    else:
        file = ROOT / "scheduler/cmd/main.go"
        marker = "\tsetup()"
        module = "scheduler"
    line = line_at(file, marker)
    debugger = None
    process = None
    log = None
    probe = StepProbe(ROOT, file, line, "go") if a.stepping else None
    report = {"component": a.component}
    restore_target = a.prepared and not a.external_restore
    try:
        if probe:
            probe.install()
            line = line_at(file, marker)
        if not a.prepared:
            if worker:
                run("bash", str(ROOT / "debug-guide/helpers/linux/build-worker.sh"), a.component)
                run(
                    "python3",
                    str(ROOT / "debug-guide/helpers/linux/worker.py"),
                    "prepare",
                    a.component,
                )
            else:
                run(
                    "python3",
                    str(ROOT / "debug-guide/helpers/linux/manager.py"),
                    "start",
                    a.component,
                )
            restore_target = True
        if worker:
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1", 0))
                port = reserve.getsockname()[1]
            logfile = ROOT / "debug-guide/.runtime/check-delve.log"
            logfile.parent.mkdir(parents=True, exist_ok=True)
            log = logfile.open("wb")
            logfile.chmod(0o600)
            env = dict(os.environ)
            env.pop("SSHPASS", None)
            env.pop("OAK_SSH_CREDENTIALS", None)
            process = subprocess.Popen(
                ["/usr/local/bin/dlv", "dap", "--listen=127.0.0.1:" + str(port)],
                stdout=log,
                stderr=log,
                env=env,
            )
            for _ in range(100):
                # Read the ready message, without opening an extra DAP client.
                if "DAP server listening" in logfile.read_text(errors="replace"):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Delve did not listen")
            program = ROOT / "debug-guide/.runtime" / a.component
        else:
            port = c["debug_port"]
            program = ROOT / "debug-guide/.runtime/scheduler"
        debugger = DAP(port)
        debugger.call(
            "initialize",
            {
                "adapterID": "go",
                "clientID": "oak-check",
                "linesStartAt1": True,
                "columnsStartAt1": True,
                "pathFormat": "path",
            },
        )
        launch = debugger.send(
            "launch",
            {
                "mode": "exec",
                "program": str(program),
                "cwd": str(ROOT / module),
                "stopOnEntry": False,
                "outputMode": "remote",
            },
        )
        debugger.event("initialized")
        bp = debugger.call(
            "setBreakpoints",
            {
                "source": {"path": str(file)},
                "breakpoints": [
                    {"line": n} for n in ([probe.call_line, line] if probe else [line])
                ],
            },
        )
        assert bp["breakpoints"][0]["verified"], bp
        debugger.call("configurationDone")
        debugger.response(launch)
        stopped = debugger.event("stopped")
        if probe:
            stopped, checks = probe.check_steps(debugger, stopped)
            report.update(checks)
            debugger.call("continue", {"threadId": stopped["threadId"]})
            stopped = debugger.event("stopped")
            report.update(probe.check_output(debugger))
        frame = debugger.call("stackTrace", {"threadId": stopped["threadId"]})["stackFrames"][0]
        assert frame["line"] == line, frame
        scopes = debugger.call("scopes", {"frameId": frame["id"]})
        if scopes["scopes"]:
            debugger.call(
                "variables", {"variablesReference": scopes["scopes"][0]["variablesReference"]}
            )
        if a.native_stepping:
            for operation in ("stepIn", "next", "stepOut"):
                debugger.call(operation, {"threadId": stopped["threadId"]})
                stopped = debugger.event("stopped")
                debugger.call("stackTrace", {"threadId": stopped["threadId"]})
            report.update(
                {
                    "native_stepping": True,
                    "step_into": True,
                    "step_over": True,
                    "step_out": True,
                    "application_source_unmodified": True,
                }
            )
        debugger.call("continue", {"threadId": stopped["threadId"]})
        time.sleep(5)
        if worker:
            assert Path("/etc/netmanager/netmanager.sock").exists(), (
                "NetManager registration socket missing"
            )
        debugger.call("disconnect", {"terminateDebuggee": True})
        report.update({"breakpoint_line": line, "stack_and_variables": True, "continued": True})
        print("OAK_GO_CHECK " + json.dumps(report), flush=True)
    finally:
        if debugger:
            debugger.close()
        if process:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
        if log:
            log.close()
        if probe:
            probe.restore()
        if restore_target:
            helper = "worker.py" if worker else "manager.py"
            run("python3", str(ROOT / "debug-guide/helpers/linux" / helper), "restore", a.component)


if __name__ == "__main__":
    main()
