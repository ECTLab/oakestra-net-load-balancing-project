"""Temporary source-edit probe used only by explicit --stepping verification."""

import json
import uuid
from pathlib import Path


class StepProbe:
    def __init__(self, root, entry, line, language):
        self.root = root
        self.entry = entry
        self.language = language
        self.original = entry.read_bytes()
        text = self.original.decode()
        lines = text.splitlines(keepends=True)
        indent = lines[line - 1][: len(lines[line - 1]) - len(lines[line - 1].lstrip())]
        self.helper = None
        tag = uuid.uuid4().hex
        if language == "python":
            snippet = (
                "def _oak_debug_check(value):\n    adjusted = value + 1\n    return adjusted * 2\n"
                "_oak_debug_value = _oak_debug_check(4)\n_oak_debug_value += 1\n"
                'print(f"OAK_CHECK_STDOUT:{_oak_debug_value}", flush=True)\n'
                'print(f"OAK_CHECK_STDERR:{_oak_debug_value}", file=__import__("sys").stderr, flush=True)\n'
            )
            self.symbol = "_oak_debug_value"
            self.function = "_oak_debug_check"
            call = "_oak_debug_value = "
        else:
            package = next(s.split()[1] for s in text.splitlines() if s.startswith("package "))
            self.helper = entry.parent / (
                "zz_oak_debug_check_"
                + tag
                + ("_test.go" if entry.name.endswith("_test.go") else ".go")
            )
            self.helper_data = (
                "package " + package + '\nimport ("fmt";"os")\n'
                "func oakDebugCheck(value int) int {\n adjusted := value + 1\n return adjusted * 2\n}\n"
                'func oakDebugOutput(value int) {\n fmt.Printf("OAK_CHECK_STDOUT:%d\\n", value)\n fmt.Fprintf(os.Stderr,"OAK_CHECK_STDERR:%d\\n", value)\n}\n'
            ).encode()
            snippet = "oakDebugValue := oakDebugCheck(4)\noakDebugValue++\noakDebugOutput(oakDebugValue)\n"
            self.symbol = "oakDebugValue"
            self.function = "oakDebugCheck"
            call = "oakDebugValue := "
        self.block = "".join(indent + s + "\n" for s in snippet.splitlines())
        lines.insert(line - 1, self.block)
        self.patched = "".join(lines).encode()
        self.call_line = next(
            i for i, s in enumerate(self.patched.decode().splitlines(), 1) if call in s
        )
        backup = Path.home() / ".cache/oakestra-debug" / root.name / "step-check-backups" / tag
        backup.mkdir(parents=True, exist_ok=True, mode=0o700)
        (backup / "source").write_bytes(self.original)
        (backup / "source").chmod(0o600)
        (backup / "manifest.json").write_text(
            json.dumps({"entry": str(entry), "helper": str(self.helper) if self.helper else None})
        )

    def install(self):
        if self.entry.read_bytes() != self.original:
            raise RuntimeError("Source changed before probe insertion")
        if self.helper:
            self.helper.write_bytes(self.helper_data)
        self.entry.write_bytes(self.patched)

    def restore(self):
        current = self.entry.read_bytes()
        if current == self.patched:
            self.entry.write_bytes(self.original)
        elif current != self.original:
            # Preserve an independent edit made while checking: remove only our block.
            block = self.block.encode()
            if current.count(block) != 1:
                raise RuntimeError("Source changed; private backup retained for review")
            self.entry.write_bytes(current.replace(block, b"", 1))
        if self.helper and self.helper.exists():
            if self.helper.read_bytes() != self.helper_data:
                raise RuntimeError("Probe helper changed; left untouched")
            self.helper.unlink()

    def check_steps(self, dap, stopped):
        def top(stop):
            return dap.call("stackTrace", {"threadId": stop["threadId"]})["stackFrames"][0]

        def step(command, stop):
            dap.call(command, {"threadId": stop["threadId"]})
            new = dap.event("stopped")
            return new, top(new)

        frame = top(stopped)
        assert frame["line"] == self.call_line, frame
        stopped, frame = step("stepIn", stopped)
        assert self.function in frame["name"], frame
        stopped, frame = step("next", stopped)
        assert self.function in frame["name"], frame
        stopped, frame = step("stepOut", stopped)
        assert Path(frame["source"]["path"]) == self.entry, frame
        if frame["line"] == self.call_line:
            stopped, frame = step("next", stopped)
        before = dap.call(
            "evaluate", {"expression": self.symbol, "frameId": frame["id"], "context": "watch"}
        )["result"]
        assert before == "10", before
        stopped, frame = step("next", stopped)
        after = dap.call(
            "evaluate", {"expression": self.symbol, "frameId": frame["id"], "context": "watch"}
        )["result"]
        assert after == "11", after
        return stopped, {
            "step_into": True,
            "step_over": True,
            "step_out": True,
            "watch_before": before,
            "watch_after": after,
            "edited_source_executed": True,
        }

    def check_output(self, dap):
        for channel in ("STDOUT", "STDERR"):
            marker = "OAK_CHECK_" + channel + ":11"
            dap.until(
                lambda m: (
                    m.get("event") == "output" and marker in m.get("body", {}).get("output", "")
                )
            )
        return {"stdout_in_debug_console": True, "stderr_in_debug_console": True}
