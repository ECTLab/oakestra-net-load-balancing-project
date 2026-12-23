#!/usr/bin/env python3
"""Exercise a real manager's debug protocol, breakpoint, HTTP request and rollback."""

import argparse
import json
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from step_probe import StepProbe

ROOT = Path(__file__).resolve().parents[3]
COMPONENTS = json.loads((ROOT / "debug-guide/config/components.json").read_text())


class DAP:
    def __init__(self, port):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=30)
        self.socket.settimeout(90)
        self.reader = self.socket.makefile("rb")
        self.seq = 0
        self.messages = []

    def send(self, command, arguments=None):
        self.seq += 1
        body = json.dumps(
            {"seq": self.seq, "type": "request", "command": command, "arguments": arguments or {}}
        ).encode()
        self.socket.sendall(("Content-Length: %s\r\n\r\n" % len(body)).encode() + body)
        return self.seq

    def receive(self):
        length = None
        while True:
            line = self.reader.readline()
            if not line:
                raise RuntimeError("Debugger connection closed")
            if line == b"\r\n":
                break
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":", 1)[1])
        if length is None:
            raise RuntimeError("Missing DAP length")
        return json.loads(self.reader.read(length))

    def until(self, predicate):
        for i, message in enumerate(self.messages):
            if predicate(message):
                return self.messages.pop(i)
        while True:
            message = self.receive()
            if predicate(message):
                return message
            self.messages.append(message)

    def response(self, seq):
        message = self.until(lambda m: m.get("type") == "response" and m.get("request_seq") == seq)
        if not message.get("success"):
            raise RuntimeError(str(message))
        return message.get("body", {})

    def call(self, command, arguments=None):
        return self.response(self.send(command, arguments))

    def event(self, name):
        return self.until(lambda m: m.get("event") == name).get("body", {})

    def close(self):
        self.reader.close()
        self.socket.close()


def line_at(path, text):
    return next(i for i, line in enumerate(path.read_text().splitlines(), 1) if text in line)


def http(url, method="GET"):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=40) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("component", choices=COMPONENTS)
    p.add_argument("--native-stepping", action="store_true")
    p.add_argument(
        "--prepared", action="store_true", help="A lab-run debug task already prepared this target"
    )
    p.add_argument(
        "--stepping",
        action="store_true",
        help="Temporarily edit the real source and verify step/watch/output support",
    )
    p.add_argument(
        "--external-restore",
        action="store_true",
        help="The workflow checker owns the post-Debug restore",
    )
    a = p.parse_args()
    c = COMPONENTS[a.component]
    if a.prepared and a.stepping:
        p.error("--stepping cannot be combined with --prepared")
    if a.external_restore and not a.prepared:
        p.error("--external-restore requires --prepared")
    manager = str(ROOT / "debug-guide/helpers/linux/manager.py")
    entry = ROOT / c["source"] / (c["package"] + "/main.py" if c.get("package") else c["entry"][0])
    if a.component == "cluster_manager":
        handler = entry.parent / "blueprints/cluster_blueprints.py"
        marker, endpoint, method = (
            "response = {",
            "http://127.0.0.1:10100/api/cluster/status",
            "GET",
        )
    elif a.component == "system_manager":
        handler = entry
        marker, endpoint, method = (
            'if request.method == "POST":',
            "http://127.0.0.1:10000/frontend/uploader",
            "GET",
        )
    elif a.component == "root_service_manager":
        handler = entry
        marker, endpoint, method = (
            "data = request.json",
            "http://127.0.0.1:10099/api/net/cluster",
            "POST",
        )
    else:
        handler = entry
        marker, endpoint, method = (
            "req_json = request.json",
            "http://127.0.0.1:10110/api/net/deployment",
            "POST",
        )
    monitor = bool(c.get("legacy") and a.component.endswith("monitor"))
    if c.get("language") == "go":
        p.error("Use check-go.py for Go components")
    if c.get("legacy") and not monitor:
        handler = entry
        endpoint = c["health_url"]
        method = "GET"
        marker = 'return "ok"'
        if a.component == "jwt_generator":
            marker = "if not request.is_json:"
            endpoint = "http://127.0.0.1:10011/create"
            method = "POST"
    bootline = line_at(entry, "signal.signal(signal.SIGINT" if monitor else "app = Flask(__name__)")
    handlerline = None if monitor else line_at(handler, marker)
    if a.native_stepping:
        bootline = line_at(entry, "configure_logging()")
    probe = StepProbe(ROOT, entry, bootline, "python") if a.stepping else None
    debugger = None
    restore_target = a.prepared and not a.external_restore
    report = {"component": a.component, "passed": False}
    try:
        if probe:
            probe.install()
            bootline = line_at(
                entry, "signal.signal(signal.SIGINT" if monitor else "app = Flask(__name__)"
            )
            handlerline = None if monitor else line_at(handler, marker)
        if not a.prepared:
            subprocess.run(["python3", manager, "start", a.component], check=True)
            restore_target = True
        debugger = DAP(c["debug_port"])
        debugger.call(
            "initialize",
            {
                "adapterID": "debugpy",
                "clientID": "oak-check",
                "linesStartAt1": True,
                "columnsStartAt1": True,
                "pathFormat": "path",
            },
        )
        attach = debugger.send(
            "attach",
            {
                "justMyCode": True,
                "subProcess": False,
                "redirectOutput": True,
                "pathMappings": [{"localRoot": str(ROOT), "remoteRoot": "/workspace"}],
            },
        )
        debugger.event("initialized")
        byfile = {str(entry): [probe.call_line, bootline] if probe else [bootline]}
        for file, lines in byfile.items():
            debugger.call(
                "setBreakpoints",
                {"source": {"path": file}, "breakpoints": [{"line": n} for n in lines]},
            )
        debugger.call("configurationDone")
        debugger.response(attach)
        stopped = debugger.event("stopped")
        if probe:
            stopped, checks = probe.check_steps(debugger, stopped)
            report.update(checks)
            debugger.call("continue", {"threadId": stopped["threadId"]})
            stopped = debugger.event("stopped")
            report.update(probe.check_output(debugger))
        stack = debugger.call("stackTrace", {"threadId": stopped["threadId"]})
        frame = stack["stackFrames"][0]
        assert frame["line"] == bootline, frame
        scopes = debugger.call("scopes", {"frameId": frame["id"]})
        variables = debugger.call(
            "variables", {"variablesReference": scopes["scopes"][0]["variablesReference"]}
        )
        report["startup_breakpoint_line"] = frame["line"]
        report["variables_inspected"] = bool(variables["variables"])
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
        if monitor:
            time.sleep(3)
            current = json.loads(subprocess.check_output(["docker", "inspect", a.component]))[0]
            assert current["State"]["Running"], "Monitor exited after continuing"
            debugger.call("disconnect", {"terminateDebuggee": False})
            report["continued_running"] = True
            report["passed"] = True
            return
        # Probe a nonexistent URL, which cannot allocate resources or change DB state.
        parts = urllib.parse.urlsplit(endpoint)
        base = parts.scheme + "://" + parts.netloc
        for _ in range(120):
            try:
                http(base + "/__oak_debug_readiness__")
                break
            except (OSError, TimeoutError):
                time.sleep(0.5)
        else:
            raise RuntimeError("Service did not become ready")
        if a.component == "cluster_manager":
            time.sleep(3)
        debugger.call(
            "setBreakpoints",
            {"source": {"path": str(handler)}, "breakpoints": [{"line": handlerline}]},
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(http, endpoint, method)
            stopped = debugger.event("stopped")
            frame = debugger.call("stackTrace", {"threadId": stopped["threadId"]})["stackFrames"][0]
            assert frame["line"] == handlerline, frame
            report["http_breakpoint_line"] = frame["line"]
            debugger.call("continue", {"threadId": stopped["threadId"]})
            report["http_status"] = future.result(timeout=45)
        expected = (400, 415) if method == "POST" else (200,)
        assert report["http_status"] in expected, report
        debugger.call("disconnect", {"terminateDebuggee": False})
        report["passed"] = True
    finally:
        if debugger:
            debugger.close()
        if probe:
            probe.restore()
        if restore_target:
            subprocess.run(["python3", manager, "restore", a.component], check=True)
        report["original_restored"] = restore_target
        print("OAK_CHECK " + json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
