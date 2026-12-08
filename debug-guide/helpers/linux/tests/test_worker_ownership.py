"""Exercise session ownership without stopping services on the test machine."""
import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock


WORKER = Path(__file__).resolve().parents[1] / "worker.py"
TREE = ast.parse(WORKER.read_text(encoding="utf-8"))


class WorkerOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="oak-worker-owner-")
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name) / "owner.json"
        self.namespace = {"STATE": self.state, "Path": Path, "json": json}
        functions = [node for node in TREE.body if isinstance(node, ast.FunctionDef)
                     and node.name in {"session_state", "resume", "watch_debugger"}]
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(WORKER), "exec"),
             self.namespace)

    def record(self, session="new"):
        self.state.write_text(json.dumps({"session_id": session, "component": "NetManager"}))

    def test_absent_owner_is_not_adopted(self):
        self.assertIsNone(self.namespace["session_state"]("old"))

    def test_new_owner_is_not_adopted_by_old_resume(self):
        self.record()
        self.assertIsNone(self.namespace["session_state"]("old"))
        self.namespace["resume"]("old")  # Must return before accessing systemctl.
        self.assertEqual(json.loads(self.state.read_text())["session_id"], "new")

    def test_old_watch_cannot_restore_new_owner(self):
        self.record()
        self.namespace["ROOT"] = Path(self.temporary.name)
        self.namespace["time"] = Mock()
        self.namespace["restore"] = Mock()
        self.namespace["run"] = Mock()
        self.namespace["watch_debugger"]("old")
        self.namespace["restore"].assert_not_called()
        self.namespace["run"].assert_not_called()

    def test_matching_owner_is_read(self):
        self.record("current")
        self.assertEqual(self.namespace["session_state"]("current")["component"], "NetManager")

    def test_legacy_record_is_not_adopted(self):
        self.state.write_text('{"component":"NetManager"}')
        self.assertIsNone(self.namespace["session_state"]("new"))

    def test_invalid_record_fails_without_changing_it(self):
        self.state.write_text("[]")
        with self.assertRaisesRegex(RuntimeError, "Invalid worker ownership"):
            self.namespace["session_state"]("new")
        self.assertEqual(self.state.read_text(), "[]")


if __name__ == "__main__":
    unittest.main()
