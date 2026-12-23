"""Predeployment check that manager.py runs inside the component image.

It compiles the component's Python files and checks the selected algorithm
class against its Algorithm protocol. Configuration arrives as JSON on stdin;
no listener, network or database is started.
"""

import ast
import inspect
import json
import sys
import traceback
from pathlib import Path

config = json.load(sys.stdin)
root = Path("/workspace")
errors = 0
count = 0


def error(path, line, message, column=1):
    global errors
    errors += 1
    try:
        path = str(Path(config["display_root"]) / Path(path).relative_to(root))
    except ValueError:
        path = str(path)
    print(f"OAK_ERROR {path}:{line}:{column}: {message}", file=sys.stderr, flush=True)


for folder in config["folders"]:
    for path in sorted((root / folder).rglob("*.py")):
        if any(part in (".venv", "__pycache__", ".git", "node_modules") for part in path.parts):
            continue
        try:
            compile(path.read_bytes(), str(path), "exec")
            count += 1
        except SyntaxError as exc:
            error(path, exc.lineno or 1, exc.msg, exc.offset or 1)
if errors:
    raise SystemExit(1)

source = root / config["source"]
if (source / "algorithms/types.py").is_file() and (source / "algorithms/__init__.py").is_file():
    sys.path.insert(0, str(source))
    try:
        from algorithms import default
        from algorithms.types import Algorithm

        cls = type(default)
        path = Path(inspect.getsourcefile(cls))
        line = inspect.getsourcelines(cls)[1]
        node = next(
            n
            for n in ast.walk(ast.parse(path.read_bytes()))
            if isinstance(n, ast.ClassDef) and n.name == cls.__name__ and n.lineno == line
        )
        required = {
            name: value
            for name, value in vars(Algorithm).items()
            if not name.startswith("_") and callable(value)
        }

        def deferred_callback(value):
            # These hooks are called synchronously. Returning a coroutine or
            # generator would otherwise leave its body unexecuted.
            candidates = [value]
            if not inspect.isroutine(value):
                candidates.append(getattr(value, "__call__", None))
            return any(
                inspect.iscoroutinefunction(fn)
                or inspect.isgeneratorfunction(fn)
                or inspect.isasyncgenfunction(fn)
                for fn in candidates
            )

        seen = set()
        for method in node.body:
            if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # A property setter/deleter intentionally reuses its property name.
                accessor = any(
                    isinstance(d, ast.Attribute) and d.attr in ("setter", "deleter")
                    for d in method.decorator_list
                )
                if method.name in seen and not accessor:
                    error(path, method.lineno, f"duplicate method {cls.__name__}.{method.name}")
                seen.add(method.name)
        for name, prototype in required.items():
            actual = getattr(default, name, None)
            if not callable(actual):
                error(path, line, f"{cls.__name__} is missing required method {name}")
                continue
            if deferred_callback(actual):
                error(
                    path,
                    line,
                    f"{cls.__name__}.{name} must be a synchronous callback, not async/generator",
                )
                continue
            parameters = list(inspect.signature(prototype).parameters.values())[1:]
            args = [
                None for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
            ]
            kwargs = {p.name: None for p in parameters if p.kind == p.KEYWORD_ONLY}
            try:
                inspect.signature(actual).bind(*args, **kwargs)
            except TypeError as exc:
                error(path, line, f"incompatible method {cls.__name__}.{name}: {exc}")

        parents = {
            child: parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)
        }

        def self_attribute(value, name):
            return (
                isinstance(value, ast.Attribute)
                and isinstance(value.value, ast.Name)
                and value.value.id == "self"
                and value.attr == name
            )

        def optional_guard(test, name):
            if self_attribute(test, name):
                return True
            if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
                return any(optional_guard(value, name) for value in test.values)
            if (
                isinstance(test, ast.Call)
                and isinstance(test.func, ast.Name)
                and test.func.id == "callable"
                and len(test.args) == 1
            ):
                return self_attribute(test.args[0], name)
            return (
                isinstance(test, ast.Compare)
                and len(test.ops) == 1
                and isinstance(test.ops[0], ast.IsNot)
                and self_attribute(test.left, name)
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None
            )

        def guarded(call, name):
            child = call
            while child in parents:
                parent = parents[child]
                if (
                    isinstance(parent, ast.If)
                    and child in parent.body
                    and optional_guard(parent.test, name)
                ):
                    return True
                child = parent
            return False

        for call in ast.walk(node):
            if not (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "self"
            ):
                continue
            name = call.func.attr
            actual = getattr(default, name, None)
            if actual is None and hasattr(default, name) and guarded(call, name):
                continue
            if not callable(actual):
                error(path, call.lineno, f"callback self.{name} is missing or not callable")
                continue
            if deferred_callback(actual):
                error(path, call.lineno, f"callback self.{name} must be synchronous")
                continue
            # Expanded arguments are determined at runtime, so do not invent a signature.
            if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
                kw.arg is None for kw in call.keywords
            ):
                continue
            try:
                signature = inspect.signature(actual)
            except (TypeError, ValueError):
                continue
            try:
                signature.bind(*[None] * len(call.args), **{kw.arg: None for kw in call.keywords})
            except TypeError as exc:
                error(path, call.lineno, f"incompatible call self.{name}: {exc}")
    except Exception as exc:
        traceback.print_exc()
        error(
            source / "algorithms/__init__.py",
            1,
            f"algorithm import/check failed: {type(exc).__name__}: {exc}",
        )
if errors:
    raise SystemExit(1)
print(
    f"OAK: {config['component']} Python compilation and algorithm contract passed ({count} files)",
    flush=True,
)
