"""Regression tests for predeployment checks; never start a service or container."""
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock


MANAGER = Path(__file__).resolve().parents[1] / "manager.py"
TREE = ast.parse(MANAGER.read_text(encoding="utf-8"))
CHECK = next(
    ast.literal_eval(node.value)
    for node in TREE.body
    if isinstance(node, ast.Assign)
    and any(isinstance(target, ast.Name) and target.id == "PYTHON_CHECK" for target in node.targets)
)
PROTOCOL = """from typing import Protocol
class Algorithm(Protocol):
    def start(self): ...
    def tick(self): ...
    def send(self, payload): ...
"""
VALID = """class TestAlgorithm:
    def __init__(self):
        self.callback = None
    def start(self):
        self.tick()
    def tick(self):
        self.send({})
    def send(self, payload):
        pass
default = TestAlgorithm()
"""


class PreflightTests(unittest.TestCase):
    def check_source(self, source, extra=None):
        # Replace only the container mount location for this isolated unit test.
        # Production checks still use their read-only /workspace mount.
        with tempfile.TemporaryDirectory(prefix="oak-preflight-test-") as temporary:
            root = Path(temporary)
            package = root / "source/algorithms"
            package.mkdir(parents=True)
            (package / "types.py").write_text(PROTOCOL, encoding="utf-8")
            (package / "__init__.py").write_text(source, encoding="utf-8")
            if extra:
                (package / "unused.py").write_text(extra, encoding="utf-8")
            script = CHECK.replace("root = Path('/workspace')", "root = Path(config['test_root'])")
            return subprocess.run(
                [sys.executable, "-c", script],
                input=json.dumps({"test_root": str(root), "display_root": str(root),
                                  "source": "source", "folders": ["source"],
                                  "component": "preflight-unit"}),
                capture_output=True, text=True, timeout=15,
            )

    def assert_rejected(self, source, message):
        result = self.check_source(source)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertIn("OAK_ERROR", result.stderr)

    def test_valid_sync_class(self):
        result = self.check_source(VALID)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_async_required_callback(self):
        self.assert_rejected(VALID.replace("def tick", "async def tick"), "synchronous")

    def test_generator_required_callback(self):
        self.assert_rejected(VALID.replace("self.send({})", "yield {}"), "synchronous")

    def test_async_generator_callback(self):
        source = VALID.replace("def tick", "async def tick").replace("self.send({})", "yield {}")
        self.assert_rejected(source, "synchronous")

    def test_missing_required_method(self):
        self.assert_rejected(VALID.replace("def send", "def missing_send"), "missing required method send")

    def test_noncallable_callback(self):
        self.assert_rejected(VALID.replace("default = TestAlgorithm()", "default = TestAlgorithm()\ndefault.send = 1"), "not callable")

    def test_wrong_internal_callback_name(self):
        self.assert_rejected(VALID.replace("self.send({})", "self.sned({})"), "self.sned")

    def test_wrong_internal_argument_count(self):
        self.assert_rejected(VALID.replace("self.send({})", "self.send()"), "incompatible call self.send")

    def test_duplicate_private_method(self):
        extra = "    def helper(self): pass\n    def helper(self): pass\n"
        self.assert_rejected(VALID.replace("default = TestAlgorithm()", extra + "default = TestAlgorithm()"), "duplicate method")

    def test_syntax_error_in_unimported_source(self):
        result = self.check_source(VALID, extra="def broken(:\n    pass\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unused.py", result.stderr)

    def test_import_failure(self):
        self.assert_rejected("raise RuntimeError('import failure')\n" + VALID, "import/check failed")

    def test_guarded_optional_callback_is_allowed(self):
        source = VALID.replace("self.send({})", "\n        if self.callback is not None:\n            self.callback({})")
        result = self.check_source(source)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_guarded_missing_attribute_is_still_rejected(self):
        source = VALID.replace("self.send({})", "\n        if self.missing is not None:\n            self.missing({})")
        self.assert_rejected(source, "self.missing")

    def test_property_setter_is_not_an_accidental_duplicate(self):
        members = """    @property
    def interval(self): return 5
    @interval.setter
    def interval(self, value): pass
"""
        result = self.check_source(VALID.replace("default = TestAlgorithm()", members + "default = TestAlgorithm()"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_async_callable_object_is_rejected(self):
        hook = "class Hook:\n    async def __call__(self, payload): pass\n"
        source = hook + VALID.replace("self.callback = None", "self.callback = Hook()").replace("self.send({})", "self.callback({})")
        self.assert_rejected(source, "must be synchronous")


class OwnershipTests(unittest.TestCase):
    def check_owner(self, state_exists, debug_label):
        function = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "start")
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            state = folder / "state.json"
            if state_exists:
                state.write_text("{}", encoding="utf-8")
            build, restore = Mock(), Mock()
            namespace = {
                "COMPONENTS": {"component": {}},
                "paths": lambda name: (folder, state, folder / "compose.json"),
                "inspect": lambda name: {"Config": {"Labels": {"oak.debug": debug_label}}},
                "build": build, "restore": restore,
            }
            exec(compile(ast.Module(body=[function], type_ignores=[]), str(MANAGER), "exec"), namespace)
            with self.assertRaisesRegex(RuntimeError, "debugger owns"):
                namespace["start"]("component")
            build.assert_not_called()
            restore.assert_not_called()

    def test_live_debug_container_cannot_be_taken_over(self):
        self.check_owner(False, "true")

    def test_recorded_owner_cannot_be_taken_over(self):
        self.check_owner(True, "false")


if __name__ == "__main__":
    unittest.main()
