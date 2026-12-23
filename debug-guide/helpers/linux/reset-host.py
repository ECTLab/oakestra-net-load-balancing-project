#!/usr/bin/env python3
"""Back up and reset ONLY this lab's Oakestra application state on one host.

Run backup on every host and inspect every success result before reset. Backups
contain private runtime configuration/database data and never belong in Git.
"""

import argparse
import gzip
import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from lab_config import load_servers

ROOT = Path(__file__).resolve().parents[3]
SERVERS = load_servers()
HOST = next((h for h in SERVERS if h["hostname"].lower() == socket.gethostname().lower()), None)


def run(*cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)


def output(*cmd):
    return subprocess.check_output(cmd).decode().strip()


def inspect(name):
    p = subprocess.run(["docker", "inspect", name], capture_output=True)
    return json.loads(p.stdout)[0] if p.returncode == 0 else None


def dumpjson(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")
    path.chmod(0o600)


def mongo_counts(name, port):
    js = 'JSON.stringify(Object.fromEntries(db.adminCommand({listDatabases:1}).databases.filter(x=>!["admin","config","local"].includes(x.name)).map(x=>[x.name,Object.fromEntries(db.getSiblingDB(x.name).getCollectionNames().map(n=>[n,db.getSiblingDB(x.name).getCollection(n).countDocuments({})]))])))'
    return json.loads(
        output("docker", "exec", name, "mongosh", "--quiet", "--port", str(port), "--eval", js)
    )


def mongo_services():
    pairs = (
        (("mongo", 10007), ("mongo_net", 10008))
        if HOST["role"] == "root"
        else (("cluster_mongo", 10107), ("cluster_mongo_net", 10108))
    )
    return pairs if HOST["role"] in ("root", "cluster") else ()


def quiesce():
    if HOST["role"] == "worker":
        run("systemctl", "stop", "nodeengine", "netmanager")
        return
    names = []
    for file in ROOT.parent.glob("*/debug-guide/config/components.json"):
        names += [n for n, c in json.loads(file.read_text()).items() if c["role"] == HOST["role"]]
    extras = [
        "oak_l3",
        "oak_exporter",
        "lab_prometheus",
        "cluster_orchestrator-root_service_manager-1",
    ]
    names += extras
    for name in names:
        c = inspect(name)
        if c and c["State"]["Running"]:
            run("docker", "stop", "--timeout", "20", name)
        if c and name in extras:
            run("docker", "update", "--restart", "no", name, stdout=subprocess.DEVNULL)


def redis(name, command):
    c = inspect(name)
    if not c:
        return None
    cmd = c["Config"].get("Cmd") or []
    password = None
    if "--requirepass" in cmd:
        password = cmd[cmd.index("--requirepass") + 1]
    else:
        # Some images put redis-server and its flags in a shell command.
        import shlex

        for item in cmd:
            words = shlex.split(item)
            if "--requirepass" in words:
                password = words[words.index("--requirepass") + 1]
    port = 6479 if name == "cluster_redis" else 6379
    payload = ("AUTH " + password + "\n" if password else "") + command + "\nQUIT\n"
    p = subprocess.run(
        ["docker", "exec", "-i", name, "redis-cli", "-p", str(port), "--raw"],
        input=payload,
        text=True,
        capture_output=True,
        check=True,
    )
    if any(x in p.stdout for x in ("NOAUTH", "WRONGPASS", "ERR ")):
        raise RuntimeError("Redis operation failed; no reset was acknowledged")
    return p.stdout


def backup(folder):
    if (folder / "complete.json").exists():
        raise RuntimeError("This backup is already complete; choose another run ID")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.chmod(0o700)
    # Record original running state before quiescing anything.
    names = (
        output("docker", "ps", "-aq").splitlines()
        if subprocess.run(["sh", "-c", "command -v docker"], capture_output=True).returncode == 0
        else []
    )
    if names:
        dumpjson(
            folder / "containers.json",
            json.loads(subprocess.check_output(["docker", "inspect", *names])),
        )
    files = [
        p
        for p in (
            "/root/.oakestra",
            "/etc/oakestra",
            "/etc/netmanager",
            "/etc/systemd/system/nodeengine.service",
            "/etc/systemd/system/netmanager.service",
            "/etc/systemd/system/nodeengine.service.d",
            "/etc/systemd/system/netmanager.service.d",
        )
        if Path(p).exists()
    ]
    if files:
        run("tar", "-czf", str(folder / "configuration.tar.gz"), *files, stderr=subprocess.DEVNULL)
        (folder / "configuration.tar.gz").chmod(0o600)
    for repo in ROOT.parent.glob("*"):
        if (repo / ".git").is_dir():
            dumpjson(
                folder / (repo.name + "-git.json"),
                {
                    "head": output("git", "-C", str(repo), "rev-parse", "HEAD"),
                    "status": output("git", "-C", str(repo), "status", "--short"),
                },
            )
    quiesce()
    counts = {}
    for name, port in mongo_services():
        counts[name] = mongo_counts(name, port)
        archive = folder / (name + ".archive.gz")
        with archive.open("wb") as f:
            run(
                "docker",
                "exec",
                name,
                "mongodump",
                "--port",
                str(port),
                "--archive",
                "--gzip",
                stdout=f,
                stderr=subprocess.DEVNULL,
            )
        archive.chmod(0o600)
        with gzip.open(archive, "rb") as f:
            while f.read(1024 * 1024):
                pass
    dumpjson(folder / "mongo-counts.json", counts)
    redis_name = "root_redis" if HOST["role"] == "root" else "cluster_redis"
    if HOST["role"] in ("root", "cluster") and inspect(redis_name):
        redis(redis_name, "SAVE")
        run(
            "docker",
            "cp",
            redis_name + ":/data/dump.rdb",
            str(folder / (redis_name + ".rdb")),
            stdout=subprocess.DEVNULL,
        )
        (folder / (redis_name + ".rdb")).chmod(0o600)
    if HOST["role"] == "worker":
        ids = output("ctr", "-n", "oakestra", "containers", "list", "-q").splitlines()
        for cid in ids:
            # Preserve container specifications and their snapshot keys. Images
            # and snapshots are deliberately retained during reset.
            safe = re.sub("[^A-Za-z0-9_.-]", "_", cid)
            dumpjson(
                folder / ("containerd-" + safe + ".json"),
                json.loads(output("ctr", "-n", "oakestra", "containers", "info", cid)),
            )
        dumpjson(folder / "containerd-ids.json", ids)
    dumpjson(
        folder / "complete.json",
        {
            "host": HOST["alias"],
            "role": HOST["role"],
            "timestamp": time.time(),
            "mongo_archives": list(counts),
        },
    )
    print("BACKUP_COMPLETE " + str(folder), flush=True)


def verify(folder):
    if not (folder / "complete.json").exists():
        raise RuntimeError("Backup is incomplete")
    counts = json.loads((folder / "mongo-counts.json").read_text())
    for source, port in mongo_services():
        image = inspect(source)["Image"]
        name = "oak-backup-verify-" + str(os.getpid())
        cid = output(
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--label",
            "oak.backup.verify=true",
            "--network",
            "none",
            "--memory",
            "1536m",
            "--tmpfs",
            "/data/db:rw,size=1g",
            "--tmpfs",
            "/data/configdb:rw,size=32m",
            image,
            "mongod",
            "--port",
            "27017",
            "--bind_ip",
            "127.0.0.1",
            "--wiredTigerCacheSizeGB",
            "0.3",
        )
        try:
            for _ in range(90):
                test = subprocess.run(
                    [
                        "docker",
                        "exec",
                        cid,
                        "mongosh",
                        "--quiet",
                        "--eval",
                        "db.adminCommand({ping:1}).ok",
                    ],
                    capture_output=True,
                )
                if test.returncode == 0:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError("Backup verification MongoDB did not start")
            with (
                (folder / (source + ".archive.gz")).open("rb") as f,
                (folder / ("verify-" + source + ".log")).open("wb") as log,
            ):
                run(
                    "docker",
                    "exec",
                    "-i",
                    cid,
                    "mongorestore",
                    "--archive",
                    "--gzip",
                    "--stopOnError",
                    "--nsExclude=admin.*",
                    "--nsExclude=config.*",
                    stdin=f,
                    stdout=log,
                    stderr=log,
                )
            actual = mongo_counts(cid, 27017)
            if actual != counts[source]:
                raise RuntimeError("Restored collection counts differ: " + source)
        finally:
            # cid is the ID returned by THIS verification run, never a global
            # cleanup selector. tmpfs data disappears with this container.
            run("docker", "rm", "-fv", cid, stdout=subprocess.DEVNULL)
    dumpjson(
        folder / "verified.json",
        {"host": HOST["alias"], "restored_collection_counts_match": True, "timestamp": time.time()},
    )
    print("BACKUP_VERIFIED " + str(folder), flush=True)


def reset(folder, confirmed):
    if not confirmed:
        raise RuntimeError("Explicit --confirm-reset is required")
    if not (folder / "verified.json").exists():
        raise RuntimeError("First verify this host backup")
    if (folder / "reset.json").exists():
        print("RESET_ALREADY_COMPLETE " + HOST["alias"])
        return
    quiesce()
    if HOST["role"] == "cluster":
        broker = inspect("mqtt")
        if broker:
            run("docker", "stop", "--timeout", "20", "mqtt", stdout=subprocess.DEVNULL)
            mount = next(m for m in broker["Mounts"] if m["Destination"] == "/mosquitto/data")
            directory = Path(mount["Source"]).resolve()
            if not directory.is_relative_to(Path("/var/lib/docker/volumes")):
                raise RuntimeError("Inspect this nonstandard MQTT data mount before clearing it")
            database = directory / "mosquitto.db"
            if database.is_symlink():
                raise RuntimeError("Refusing a symlink MQTT database")
            if database.exists():
                target = folder / "mosquitto.db"
                shutil.copy2(database, target)
                target.chmod(0o600)
                if database.read_bytes() != target.read_bytes():
                    raise RuntimeError("MQTT backup verification failed")
                database.unlink()
            run("docker", "start", "mqtt", stdout=subprocess.DEVNULL)
    for name, port in mongo_services():
        js = 'db.adminCommand({listDatabases:1}).databases.filter(x=>!["admin","config","local"].includes(x.name)).forEach(x=>{db.getSiblingDB(x.name).dropDatabase()})'
        run(
            "docker",
            "exec",
            name,
            "mongosh",
            "--quiet",
            "--port",
            str(port),
            "--eval",
            js,
            stdout=subprocess.DEVNULL,
        )
        if mongo_counts(name, port):
            raise RuntimeError("Application databases remain: " + name)
    if HOST["role"] in ("root", "cluster"):
        redis("root_redis" if HOST["role"] == "root" else "cluster_redis", "FLUSHALL SYNC")
    if HOST["role"] == "worker":
        ids = json.loads((folder / "containerd-ids.json").read_text())
        for cid in ids:
            subprocess.run(
                ["ctr", "-n", "oakestra", "tasks", "kill", "--signal", "SIGTERM", cid],
                capture_output=True,
            )
        time.sleep(2)
        for cid in ids:
            subprocess.run(
                ["ctr", "-n", "oakestra", "tasks", "kill", "--signal", "SIGKILL", cid],
                capture_output=True,
            )
            subprocess.run(
                ["ctr", "-n", "oakestra", "tasks", "delete", "--force", cid], capture_output=True
            )
            run("ctr", "-n", "oakestra", "containers", "delete", cid)
            safe = re.sub("[^A-Za-z0-9_.-]", "_", cid)
            spec = json.loads((folder / ("containerd-" + safe + ".json")).read_text())
            for ns in spec.get("Spec", spec.get("spec", {})).get("linux", {}).get("namespaces", []):
                path = Path(ns.get("path", ""))
                if (
                    ns.get("type") == "network"
                    and str(path.parent) in ("/run/netns", "/var/run/netns")
                    and path.name
                ):
                    subprocess.run(["ip", "netns", "delete", path.name], capture_output=True)
        # Remove only the previously installed experimental ingress override.
        old = Path("/etc/systemd/system/netmanager.service.d/60-oakestra-ingress.conf")
        if old.exists():
            (folder / "60-oakestra-ingress.conf").write_bytes(old.read_bytes())
            old.unlink()
        run("systemctl", "daemon-reload")
    dumpjson(folder / "reset.json", {"host": HOST["alias"], "timestamp": time.time()})
    print("RESET_COMPLETE " + HOST["alias"], flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["backup", "verify", "reset"])
    p.add_argument("--run-id", required=True)
    p.add_argument("--confirm-reset", action="store_true")
    a = p.parse_args()
    if not HOST or HOST["role"] == "loadgen":
        p.error("Run on an Oakestra controller or worker")
    if not re.fullmatch("[A-Za-z0-9_-]+", a.run_id):
        p.error("Invalid run ID")
    if os.geteuid() != 0:
        p.error("Run as root")
    folder = Path("/root/oakestra-backups") / a.run_id
    if a.action == "backup":
        backup(folder)
    elif a.action == "verify":
        verify(folder)
    else:
        reset(folder, a.confirm_reset)


if __name__ == "__main__":
    main()
