#!/usr/bin/env python3
"""Prepare a development host once; preserve existing checkouts and application data."""

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".config/oakestra-debug/inventory.json"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def disable_legacy_boot_replay():
    """Retire only the known lab installer replay; Docker keeps source services up."""
    unit = "oakestra-lab.service"
    result = subprocess.run(["systemctl", "cat", unit], capture_output=True, text=True)
    if result.returncode or not all(
        marker in result.stdout
        for marker in (
            "Description=Oakestra lab stack (replay compose at boot)",
            "ExecStart=/usr/local/sbin/oak-boot",
        )
    ):
        return  # An absent or unrelated service is outside this setup's scope.
    enabled = subprocess.run(
        ["systemctl", "is-enabled", unit], capture_output=True, text=True
    ).stdout.strip()
    active = subprocess.run(
        ["systemctl", "is-active", unit], capture_output=True, text=True
    ).stdout.strip()
    if enabled == "disabled" and active == "inactive":
        return
    backup = Path.home() / ".cache/oakestra-debug/legacy-boot"
    backup.mkdir(parents=True, exist_ok=True, mode=0o700)
    snapshot = backup / "before.json"
    if not snapshot.exists():
        snapshot.write_text(
            json.dumps({"unit": result.stdout, "enabled": enabled, "active": active}, indent=2)
        )
        snapshot.chmod(0o600)
    run("systemctl", "disable", "--now", unit)
    subprocess.run(["systemctl", "reset-failed", unit], capture_output=True)
    print("Legacy installer replay disabled; source services use their own restart policies.")


def ensure_go():
    found = shutil.which("go")
    if found:
        match = re.search(r"go(\d+)\.(\d+)", subprocess.check_output([found, "version"], text=True))
        if match and tuple(map(int, match.groups())) >= (1, 26):
            return
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
    if not arch:
        raise RuntimeError("Install a supported Go toolchain manually for this architecture.")
    with urllib.request.urlopen("https://go.dev/dl/?mode=json&include=all", timeout=30) as response:
        releases = json.load(response)
    release = next(r for r in releases if r["version"] == "go1.26.0")
    item = next(
        f
        for f in release["files"]
        if f["os"] == "linux" and f["arch"] == arch and f["kind"] == "archive"
    )
    with tempfile.TemporaryDirectory(prefix="oakestra-go-") as folder:
        archive = Path(folder) / item["filename"]
        urllib.request.urlretrieve("https://go.dev/dl/" + item["filename"], archive)
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == item["sha256"], (
            "Go archive checksum mismatch"
        )
        destination = Path("/usr/local/go")
        if destination.exists():
            destination.rename(Path("/usr/local") / ("go.before-oakestra-" + str(int(time.time()))))
        with tarfile.open(archive) as package:
            for member in package.getmembers():
                if (member.name != "go" and not member.name.startswith("go/")) or ".." in Path(
                    member.name
                ).parts:
                    raise RuntimeError("Invalid Go archive entry")
            package.extractall("/usr/local")
    link = Path("/usr/local/bin/go")
    if link.is_symlink():
        link.unlink()
    if link.exists():
        link.rename(link.with_name("go.before-oakestra-" + str(int(time.time()))))
    link.symlink_to("/usr/local/go/bin/go")


def main():
    if os.geteuid() != 0:
        raise RuntimeError("Provision runs as root on the selected Linux host.")
    config = json.loads(CONFIG.read_text())
    host = next(
        h for h in config["servers"] if h["hostname"].lower() == socket.gethostname().lower()
    )
    role = host["role"]
    if role in ("root", "cluster") and not shutil.which("docker"):
        raise RuntimeError(
            "Install the normal Oakestra deployment for this role first; its containers supply runtime settings."
        )
    os.environ["PATH"] = "/usr/local/bin:/usr/local/go/bin:" + os.environ.get("PATH", "")
    packages = {"git": "git", "ssh": "openssh-client", "sshpass": "sshpass", "tmux": "tmux"}
    if role == "loadgen":
        packages["tsung"] = "tsung"
    missing = [package for command, package in packages.items() if not shutil.which(command)]
    if missing:
        run("apt-get", "update")
        run(
            "apt-get",
            "install",
            "-y",
            *missing,
            env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"),
        )
    if role != "loadgen":
        ensure_go()
        for command, module in [
            ("dlv", "github.com/go-delve/delve/cmd/dlv@latest"),
            ("gopls", "golang.org/x/tools/gopls@latest"),
        ]:
            if not shutil.which(command):
                run(
                    "go",
                    "install",
                    module,
                    env=dict(os.environ, GOBIN="/usr/local/bin", CGO_ENABLED="0"),
                )
    parent = Path(config["remoteRoot"])
    parent.mkdir(parents=True, exist_ok=True)
    repos = []
    for key in ("core", "net"):
        item = config["repositories"][key]
        repo = parent / item["directory"]
        if not repo.exists():
            run("git", "clone", "--branch", item["branch"], item["url"], str(repo))
        elif not (repo / ".git").is_dir():
            raise RuntimeError("Existing development directory is not a Git checkout: " + str(repo))
        # Never pull, reset or replace an existing checkout, including uncommitted work.
        helper = repo / "debug-guide/helpers/linux"
        if not helper.is_dir():
            raise RuntimeError(
                "Update the debug-guide files in this checkout before provisioning; no source was reset."
            )
        repos.append((repo, helper))
    if role in ("root", "cluster"):
        disable_legacy_boot_replay()
    for repo, helper in repos:
        if role != "loadgen":
            owned = json.loads((repo / "debug-guide/config/components.json").read_text())
            owned.update(
                json.loads((repo / "debug-guide/config/worker-components.json").read_text())
            )
            for component, spec in sorted(owned.items(), key=lambda item: item[1].get("order", 50)):
                if spec["role"] != role:
                    continue
                command = "worker.py" if spec.get("worker") else "manager.py"
                run("python3", str(helper / command), "ensure", component)
        run("bash", str(helper / "setup-editor.sh"))
    print(
        "PROVISION_READY: tools and source Release are ready; existing application data and checkouts were preserved."
    )


if __name__ == "__main__":
    main()
