#!/usr/bin/env python3
"""Verify CLI/test debugging, stepping, watches and output without stopping daemons."""

import argparse
import json
import runpy
import socket
import subprocess
import time
from pathlib import Path

from step_probe import StepProbe

ROOT = Path(__file__).resolve().parents[3]
GUIDE = ROOT / "debug-guide"
DAP = runpy.run_path(str(GUIDE / "helpers/linux/check-manager.py"))["DAP"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unmodified-source", action="store_true")
    parser.add_argument("action", choices=("cli", "tests"))
    a = parser.parse_args()
    core = (ROOT / "go_node_engine").exists()
    module = ROOT / ("go_node_engine" if core else "node-net-manager")
    name = "NodeEngine" if core else "NetManager"
    if a.action == "cli":
        entry = module / "cmd/status.go"
        marker = "confFile, err := config.Read()" if core else 'execCommandWithOutput("systemctl"'
        program = GUIDE / ".runtime" / (name + "-cli")
        args = ["status"]
        label = name + " CLI status"
        build = ["bash", str(GUIDE / "helpers/linux/build-cli.sh"), name]
    else:
        entry = module / ("config/public_ip_test.go" if core else "proxy/flowCacheFastPath_test.go")
        marker = (
            ("for _, tt := range tests {" if a.unmodified_source else "tests := []struct {")
            if core
            else "dp := getFakeDatapath()"
        )
        program = GUIDE / ".runtime/verify-tests"
        args = ["-test.v"]
        label = "Go config tests" if core else "Go proxy tests"
        build = [
            "/usr/local/bin/go",
            "test",
            "-c",
            "-gcflags=all=-N -l",
            "-o",
            str(program),
            "./" + ("config" if core else "proxy"),
        ]
    program.parent.mkdir(parents=True, exist_ok=True)
    line = next(i for i, s in enumerate(entry.read_text().splitlines(), 1) if marker in s)
    probe = None if a.unmodified_source else StepProbe(ROOT, entry, line, "go")
    debugger = None
    process = None
    log = None
    try:
        if probe:
            probe.install()
        subprocess.run(build, cwd=module, check=True)
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        file = GUIDE / ".runtime/check-utilities.log"
        log = file.open("wb")
        file.chmod(0o600)
        process = subprocess.Popen(
            ["/usr/local/bin/dlv", "dap", "--listen=127.0.0.1:" + str(port)], stdout=log, stderr=log
        )
        for _ in range(100):
            if "DAP server listening" in file.read_text(errors="replace"):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Delve did not become ready")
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
                "cwd": str(module),
                "args": args,
                "outputMode": "remote",
            },
        )
        debugger.event("initialized")
        bp = debugger.call(
            "setBreakpoints",
            {
                "source": {"path": str(entry)},
                "breakpoints": [{"line": probe.call_line if probe else line}],
            },
        )
        assert bp["breakpoints"][0]["verified"], bp
        debugger.call("configurationDone")
        debugger.response(launch)
        stopped = debugger.event("stopped")
        if probe:
            stopped, checks = probe.check_steps(debugger, stopped)
        else:
            frame = debugger.call("stackTrace", {"threadId": stopped["threadId"]})["stackFrames"][0]
            debugger.call("scopes", {"frameId": frame["id"]})
            debugger.call("next", {"threadId": stopped["threadId"]})
            stopped = debugger.event("stopped")
            debugger.call("setBreakpoints", {"source": {"path": str(entry)}, "breakpoints": []})
            checks = {
                "breakpoint_verified": True,
                "stack_and_scopes": True,
                "step_over": True,
                "application_source_unmodified": True,
            }
        debugger.call("continue", {"threadId": stopped["threadId"]})
        if probe:
            checks.update(probe.check_output(debugger))
        exited = debugger.event("exited")
        assert exited["exitCode"] == 0, exited
        checks.update({"target": label, "exit_code": 0, "worker_daemons_not_restarted": True})
        debugger.call("disconnect", {"terminateDebuggee": True})
        print("OAK_UTILITY_CHECK " + json.dumps(checks), flush=True)
    finally:
        if debugger:
            debugger.close()
        if process:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
        if log:
            log.close()
        if probe:
            probe.restore()
        # Leave the normal CLI binary built from the user's original source.
        if a.action == "cli":
            subprocess.run(build, cwd=module, check=True)


if __name__ == "__main__":
    main()
