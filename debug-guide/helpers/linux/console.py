#!/usr/bin/env python3
"""Stream a selected component's container/file/systemd logs into a VS Code task."""

import argparse
import codecs
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GUIDE = ROOT / "debug-guide"
CACHE = Path.home() / ".cache/oakestra-debug" / ROOT.name / "consoles"
OWNED = json.loads((GUIDE / "config/components.json").read_text())
OWNED.update(json.loads((GUIDE / "config/worker-components.json").read_text()))
LOG_CHUNK_BYTES = 16384
QUEUED_CHUNKS = 128


class LogOutput:
    """Send logs without making service recovery wait for a slow terminal."""

    def __init__(self, disconnected):
        self._disconnected = disconnected
        self._changed = threading.Condition()
        self._control = deque()
        self._logs = deque()
        self._skipped = 0
        self._closing = False
        self._fd = sys.stdout.fileno()
        self._thread = threading.Thread(target=self._send, daemon=True)

    def start(self):
        self._thread.start()

    def write(self, message, *, control=False):
        data = message.encode("utf-8", errors="replace")
        with self._changed:
            if self._closing:
                return
            queue = self._control if control else self._logs
            if len(queue) == QUEUED_CHUNKS:
                self._skipped += 1
                if not control:
                    return
                queue.popleft()
            queue.append(data)
            self._changed.notify()

    def close(self):
        with self._changed:
            self._closing = True
            self._changed.notify()
        if self._thread.ident is not None:
            self._thread.join(timeout=0.5)

    def _send(self):
        try:
            while True:
                with self._changed:
                    self._changed.wait_for(lambda: self._control or self._logs or self._closing)
                    if self._control:
                        data = self._control.popleft()
                    elif self._logs:
                        data = self._logs.popleft()
                        if self._skipped:
                            notice = f"[OAK] {self._skipped} log chunks skipped while the terminal was busy.\n"
                            data = notice.encode("utf-8") + data
                            self._skipped = 0
                    else:
                        return
                # The desktop may stop reading indefinitely. Only this daemon
                # writes to its fd, so Stop and service recovery can still run.
                remaining = memoryview(data)
                while remaining:
                    remaining = remaining[os.write(self._fd, remaining) :]
        except OSError:
            self._disconnected.set()


def birth(pid):
    try:
        return Path("/proc", str(pid), "stat").read_text().split(") ", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def state_path(name):
    return CACHE / (name + ".json")


@contextmanager
def console_lock(name):
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (CACHE / (name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def stop_current(name, session_id=None):
    """Stop the recorded follower while holding this component's lock."""
    file = state_path(name)
    try:
        record = json.loads(file.read_text())
    except FileNotFoundError:
        return
    if (
        not isinstance(record, dict)
        or type(record.get("pid")) is not int
        or record["pid"] <= 1
        or not isinstance(record.get("birth"), str)
    ):
        raise RuntimeError("Invalid console ownership record; inspect it before removing it")
    if session_id is not None and record.get("session_id") != session_id:
        return
    pid = record["pid"]
    if birth(pid) != record["birth"]:
        file.unlink(missing_ok=True)
        return
    try:
        args = Path("/proc", str(pid), "cmdline").read_bytes().split(b"\0")
        cwd = Path("/proc", str(pid), "cwd").resolve(strict=True)
        script = Path(__file__).resolve()
        if not any(
            arg
            and (cwd / os.fsdecode(arg)).resolve() == script
            and args[index + 1 : index + 3] == [b"follow", os.fsencode(name)]
            for index, arg in enumerate(args)
        ):
            raise RuntimeError("Console PID identity changed; left untouched")
        if birth(pid) == record["birth"]:
            os.kill(pid, signal.SIGTERM)
            # A stopped log viewer must run its cleanup handler. This signal
            # is sent to the verified follower, outside the debugger process.
            proc = Path("/proc", str(pid), "stat").read_text().partition(") ")[2]
            if proc.startswith("T ") and birth(pid) == record["birth"]:
                os.kill(pid, signal.SIGCONT)
    except (FileNotFoundError, ProcessLookupError):
        file.unlink(missing_ok=True)
        return
    for _ in range(150):
        if not file.exists():
            return
        if birth(pid) != record["birth"]:
            file.unlink(missing_ok=True)
            return
        time.sleep(0.1)
    raise RuntimeError("Previous console did not stop")


def stop(name, session_id=None):
    with console_lock(name):
        stop_current(name, session_id)


def finish_reader(process):
    if process.stdin:
        try:
            process.stdin.close()
        except OSError:
            pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


FILE_READER = r"""
import os,select,stat,sys,time
paths=sys.argv[1:];handles={};lastscan=0
def open_log(path, flags):
 return os.open(path, flags | os.O_NONBLOCK)
print('OAK_FILE_STREAM_READY',flush=True)
while True:
 now=time.monotonic();candidates=[p+s for p in paths for s in ('.2','.1','')]
 if now-lastscan>1:
  lastscan=now
  for process in os.listdir('/proc'):
   if not process.isdigit() or int(process)==os.getpid():continue
   try:
    for name in os.listdir('/proc/'+process+'/fd'):
     fd='/proc/'+process+'/fd/'+name
     try:
      target=os.readlink(fd).removesuffix(' (deleted)')
      if any(target==p or target.startswith(p+'.') for p in paths):candidates.append(fd)
     except OSError:pass
   except OSError:pass
 for path in candidates:
  try:
   f=open(path,'rb',opener=open_log);st=os.fstat(f.fileno());key=(st.st_dev,st.st_ino)
   if not stat.S_ISREG(st.st_mode):f.close();continue
   if key in handles:f.close();handles[key][1]=now
   else:f.seek(max(0,st.st_size-16384));handles[key]=[f,now]
  except OSError:pass
 for key,(f,seen) in list(handles.items()):
  try:
   if os.fstat(f.fileno()).st_size<f.tell():f.seek(0)
   chunk=f.read(262144)
   if chunk:sys.stdout.buffer.write(chunk);sys.stdout.buffer.flush()
   if now-seen>30:f.close();del handles[key]
  except OSError:f.close();del handles[key]
 while len(handles)>64:
  key=min(handles,key=lambda k:handles[k][1]);handles.pop(key)[0].close()
 if select.select([sys.stdin],[],[],.05)[0]:break
for f,_ in handles.values():f.close()
"""


def follow(name, session_id=None):
    os.environ.pop("SSHPASS", None)
    os.environ.pop("OAK_SSH_CREDENTIALS", None)
    ended = threading.Event()
    children = set()
    threads = []
    readiness = []
    guard = threading.Lock()
    output = LogOutput(ended)
    stop_requested = False

    def request_stop(*_):
        # A signal can interrupt this thread while it holds an Event lock.
        nonlocal stop_requested
        stop_requested = True

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, request_stop)
    file = state_path(name)
    pid = os.getpid()
    # Claim the slot only after the old reader removes its record. Its cleanup
    # never takes this lock, so a waiting handoff cannot deadlock with Stop.
    with console_lock(name):
        if stop_requested:
            return
        stop_current(name)
        temporary = file.with_name(f".{file.name}.{pid}.tmp")
        try:
            temporary.write_text(
                json.dumps({"pid": pid, "birth": birth(pid), "session_id": session_id})
            )
            temporary.chmod(0o600)
            temporary.replace(file)
        finally:
            temporary.unlink(missing_ok=True)

    def stream(label, args, input_pipe=False):
        connected = threading.Event()
        readiness.append(connected)

        def read():
            while not ended.is_set():
                with guard:
                    if ended.is_set():
                        return
                    try:
                        reader = subprocess.Popen(
                            args,
                            stdin=subprocess.PIPE if input_pipe else subprocess.DEVNULL,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            bufsize=0,
                        )
                    except OSError as error:
                        output.write(f"[{name}/{label}] {error}\n")
                        return
                    children.add(reader)
                    if not input_pipe:
                        connected.set()
                try:
                    with reader.stdout:
                        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                        if input_pipe:
                            handshake = reader.stdout.readline(LOG_CHUNK_BYTES)
                            if handshake == b"OAK_FILE_STREAM_READY\n":
                                connected.set()
                            elif handshake:
                                output.write(f"[{name}/{label}] {decoder.decode(handshake)}\n")
                        while not ended.is_set():
                            chunk = reader.stdout.read(LOG_CHUNK_BYTES)
                            text = decoder.decode(chunk, final=not chunk)
                            if text:
                                output.write(
                                    "".join(
                                        f"[{name}/{label}] {line}\n" for line in text.splitlines()
                                    )
                                )
                            if not chunk:
                                break
                finally:
                    finish_reader(reader)
                    with guard:
                        children.discard(reader)
                ended.wait(1)  # Reattach after a normal service/container restart.

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        threads.append(thread)

    try:
        c = OWNED[name]
        if c.get("worker"):
            unit = "netmanager" if name == "NetManager" else "nodeengine"
            debug = Path("/run/oakestra-worker-debug.json")
            selected = debug.exists() and json.loads(debug.read_text()).get("component") == name
            if selected:
                output.write(
                    "Debug stdout/stderr (including Go logger output) appears in DEBUG CONSOLE.\n"
                )
            else:
                stream(
                    "journal",
                    [
                        "journalctl",
                        "--follow",
                        "--no-pager",
                        "--output=short-iso",
                        "-n",
                        "30",
                        "-u",
                        unit,
                    ],
                )
                # The lab's installed units append their stdout/stderr to these files.
                paths = [p for p in ("/var/log/oakestra/" + unit + ".log",) if Path(p).exists()]
                if paths:
                    stream("file", ["tail", "-n", "30", "-F", *paths])
        else:
            stream(
                "container", ["docker", "logs", "--follow", "--timestamps", "--tail", "40", name]
            )
            if c.get("log_files"):
                stream(
                    "file",
                    [
                        "docker",
                        "exec",
                        "-i",
                        name,
                        "/usr/local/bin/python",
                        "-u",
                        "-c",
                        FILE_READER,
                        *c["log_files"],
                    ],
                    True,
                )
        deadline = time.monotonic() + 15
        while (
            not stop_requested
            and not all(event.is_set() for event in readiness)
            and not ended.wait(0.1)
        ):
            if time.monotonic() >= deadline:
                output.write("OAK: Log reader did not become ready\n", control=True)
                output.start()
                return 1
        if not stop_requested and not ended.is_set():
            output.write("OAK_CONSOLE_READY " + name + "\n", control=True)
            output.start()
            while not stop_requested and not ended.wait(0.1):
                pass
    finally:
        ended.set()
        with guard:
            readers = tuple(children)
        for reader in readers:
            finish_reader(reader)
        for thread in threads:
            thread.join(timeout=1)
        try:
            if json.loads(file.read_text()).get("pid") == pid:
                file.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        output.write("OAK_CONSOLE_STOPPED " + name + "\n", control=True)
        output.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("follow", "stop", "restore"))
    p.add_argument("component", choices=OWNED)
    p.add_argument("--session", help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.session is not None and not re.fullmatch("[a-f0-9]{32}", a.session):
        p.error("A console session must be a 32-character hexadecimal identifier")
    if a.action == "follow":
        raise SystemExit(follow(a.component, a.session))
    try:
        stop(a.component, a.session)
    except (RuntimeError, OSError, ValueError) as error:
        if a.action != "restore":
            raise
        print(
            f"OAK: could not stop the log viewer ({error}). Restoring the service.", file=sys.stderr
        )
    if a.action == "restore":
        helper = "worker.py" if OWNED[a.component].get("worker") else "manager.py"
        session = ["--session", a.session] if a.session else []
        restored = subprocess.run(
            ["python3", str(GUIDE / "helpers/linux" / helper), "restore", a.component, *session]
        )
        if restored.returncode:
            raise SystemExit(restored.returncode)


if __name__ == "__main__":
    main()
