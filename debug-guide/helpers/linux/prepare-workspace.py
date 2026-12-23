#!/usr/bin/env python3
"""Create an ignored VS Code workspace containing only this host's components."""

import argparse
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path
from tempfile import mkstemp

from lab_config import load_servers

ROOT = Path(__file__).resolve().parents[3]
GUIDE = ROOT / "debug-guide"


def component_of(config):
    task = config.get("preLaunchTask", "")
    if task.startswith("OAK: lab debug "):
        return task.removeprefix("OAK: lab debug ")
    args = config.get("args", [])
    if args[:1] == ["release"] and len(args) >= 2:
        return args[1]
    return None


def save_workspace(path, workspace):
    """Leave complete workspace JSON available during concurrent launches."""
    content = json.dumps(workspace, indent=2) + "\n"
    try:
        if path.read_text(encoding="utf-8") == content:
            return
    except FileNotFoundError:
        pass
    handle, name = mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def make_workspace(root, host, component, mode):
    guide = root / "debug-guide"
    core = (root / "go_node_engine").is_dir()
    canonical = (
        guide
        / "templates"
        / ("oakestra-core.code-workspace" if core else "oakestra-net.code-workspace")
    )
    workspace = json.loads(canonical.read_text())
    workspace["folders"] = [{"path": str(root), "name": root.name}]
    settings = workspace["settings"]
    settings.update(
        {
            "terminal.integrated.cwd": str(root),
            "terminal.integrated.defaultProfile.linux": "bash",
            "workbench.startupEditor": "none",
            "window.title": root.name
            + " | "
            + host["alias"]
            + " | "
            + mode.title()
            + " | ${activeEditorShort}",
        }
    )
    if host["role"] == "loadgen":
        if component != "loadgen" or mode != "debug":
            raise ValueError(
                "Load Generator uses an editing/tmux workspace, not a service debugger"
            )
        workspace.pop("launch", None)
        settings["oakestra.developmentWorkspace"] = False
        settings.pop("go.toolsEnvVars", None)
        settings.pop("go.alternateTools", None)
        settings["python.defaultInterpreterPath"] = "/usr/bin/python3"
        workspace["extensions"]["recommendations"] = ["ms-python.python"]
        tasks = []
        for action in ("status", "stop"):
            task = {
                "label": "OAK: Tsung " + action,
                "type": "process",
                "command": "python3",
                "args": ["${workspaceFolder}/debug-guide/helpers/linux/load-controller.py", action],
                "problemMatcher": [],
                "presentation": {"reveal": "always", "panel": "dedicated"},
            }
            tasks.append(task)
        tasks.append(
            {
                "label": "OAK: Tsung attach",
                "type": "process",
                "command": "tmux",
                "args": ["attach-session", "-t", "=oakestra-tsung"],
                "problemMatcher": [],
            }
        )
        workspace["tasks"] = {"version": "2.0.0", "tasks": tasks}
        return workspace
    owned = json.loads((guide / "config/components.json").read_text())
    owned.update(json.loads((guide / "config/worker-components.json").read_text()))
    if component not in owned or owned[component]["role"] != host["role"]:
        raise ValueError("Selected component does not belong on this host")
    configurations = [
        c
        for c in workspace["launch"]["configurations"]
        if (component_of(c) in owned and owned[component_of(c)]["role"] == host["role"])
        or (c.get("preLaunchTask", "").startswith("OAK: build CLI ") and host["role"] == "worker")
    ]
    selected = [
        c
        for c in configurations
        if component_of(c) == component and bool(c.get("noDebug")) == (mode == "release")
    ]
    if len(selected) != 1:
        raise ValueError("Expected exactly one selected launch profile")
    workspace["launch"]["configurations"] = selected + [
        c for c in configurations if c is not selected[0]
    ]
    all_tasks = {t["label"]: t for t in workspace["tasks"]["tasks"]}
    keep = set()

    def keep_task(label):
        if label in keep:
            return
        if label not in all_tasks:
            raise ValueError("Missing task: " + label)
        keep.add(label)
        deps = all_tasks[label].get("dependsOn", [])
        for dependency in [deps] if isinstance(deps, str) else deps:
            keep_task(dependency)

    for config in configurations:
        for key in ("preLaunchTask", "postDebugTask"):
            if key in config:
                keep_task(config[key])
    workspace["tasks"]["tasks"] = [t for t in workspace["tasks"]["tasks"] if t["label"] in keep]
    if host["role"] == "worker":
        settings["python.defaultInterpreterPath"] = "/usr/bin/python3"
    elif core:
        item = owned[component]
        legacy = root / item["source"] / ".venv/bin/python"
        settings["python.defaultInterpreterPath"] = str(
            legacy if legacy.exists() else root / ".venv/bin/python"
        )
    return workspace


def main():
    # VS Code may create per-host folder preferences. Keep them local to this
    # checkout without removing the user's file or changing global Git rules.
    exclude = Path(
        subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--git-path", "info/exclude"], text=True
        ).strip()
    )
    if not exclude.is_absolute():
        exclude = ROOT / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    previous = exclude.read_text() if exclude.exists() else ""
    if "/.vscode/settings.json" not in previous.splitlines():
        exclude.write_text(previous.rstrip() + "\n/.vscode/settings.json\n")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("debug", "release"), default="debug")
    parser.add_argument("--component", required=True)
    args = parser.parse_args()
    host = next(
        (h for h in load_servers() if h["hostname"].lower() == socket.gethostname().lower()), None
    )
    if not host or os.geteuid() != 0:
        parser.error("Run as root on a server in the private inventory")
    required = (
        ["python3", "git", "tmux"]
        if host["role"] == "loadgen"
        else ["python3", "git", "sshpass", "go", "gopls", "dlv"]
    )
    if host["role"] in ("root", "cluster"):
        required.append("docker")
    missing = [tool for tool in required if not shutil.which(tool)]
    if missing:
        parser.error("Missing server tools: " + ", ".join(missing))
    workspace = make_workspace(ROOT, host, args.component, args.mode)
    interpreter = Path(
        workspace["settings"]["python.defaultInterpreterPath"].replace(
            "${workspaceFolder}", str(ROOT)
        )
    )
    if not interpreter.exists():
        parser.error(
            "Editor interpreter missing; run bash debug-guide/helpers/linux/setup-editor.sh on this server"
        )
    if host["role"] != "loadgen" and not (GUIDE / ".runtime/go.work").exists():
        parser.error(
            "Go workspace missing; run bash debug-guide/helpers/linux/setup-editor.sh on this server"
        )
    if host["role"] != "loadgen":
        work = GUIDE / ".runtime/go.work"
        # Remove only the former practice module from an existing workspace.
        legacy_module = ROOT / "debug-guide/examples/go-demo"
        if str(legacy_module) in work.read_text():
            subprocess.run(
                ["/usr/local/bin/go", "work", "edit", "-dropuse=" + str(legacy_module)],
                cwd=ROOT,
                env=dict(os.environ, GOWORK=str(work)),
                check=True,
            )
    output = (
        GUIDE
        / ".runtime/workspaces"
        / (args.mode.title() + "-" + args.component + ".code-workspace")
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    save_workspace(output, workspace)
    print("Ready: " + host["alias"] + " (" + host["role"] + ")")
    if host["role"] != "loadgen":
        print("First F5 profile: " + workspace["launch"]["configurations"][0]["name"])
    print(output)
    print("Workspace preparation does not start, stop, rebuild or reset services.")


if __name__ == "__main__":
    main()
