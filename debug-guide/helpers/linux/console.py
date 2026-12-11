#!/usr/bin/env python3
"""Stream a selected component's container/file/systemd logs into a VS Code task."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

ROOT=Path(__file__).resolve().parents[3]
GUIDE=ROOT/'debug-guide'
CACHE=Path.home()/'.cache/oakestra-debug'/ROOT.name/'consoles'
OWNED=json.loads((GUIDE/'config/components.json').read_text())
OWNED.update(json.loads((GUIDE/'config/worker-components.json').read_text()))

def birth(pid):
    try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
    except (OSError,IndexError):return None

def state_path(name):
    return CACHE / (name + '.json')


@contextmanager
def console_lock(name):
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (CACHE / (name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def stop_current(name):
    """Stop the recorded follower while holding this component's lock."""
    file = state_path(name)
    try:
        record = json.loads(file.read_text())
    except FileNotFoundError:
        return
    if (not isinstance(record, dict) or type(record.get('pid')) is not int
            or record['pid'] <= 1 or not isinstance(record.get('birth'), str)):
        raise RuntimeError('Invalid console ownership record; inspect it before removing it')
    pid = record['pid']
    if birth(pid) != record['birth']:
        file.unlink(missing_ok=True)
        return
    try:
        args = Path('/proc', str(pid), 'cmdline').read_bytes().split(b'\0')
        cwd = Path('/proc', str(pid), 'cwd').resolve(strict=True)
        script = Path(__file__).resolve()
        if not any(arg and (cwd / os.fsdecode(arg)).resolve() == script for arg in args):
            raise RuntimeError('Console PID identity changed; left untouched')
        if birth(pid) == record['birth']:
            os.kill(pid, signal.SIGTERM)
    except (FileNotFoundError, ProcessLookupError):
        file.unlink(missing_ok=True)
        return
    for _ in range(150):
        if not file.exists():
            return
        if birth(pid) != record['birth']:
            file.unlink(missing_ok=True)
            return
        time.sleep(.1)
    raise RuntimeError('Previous console did not stop')


def stop(name):
    with console_lock(name):
        stop_current(name)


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

FILE_READER=r"""
import os,select,sys,time
paths=sys.argv[1:];handles={};lastscan=0;ready=False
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
   f=open(path,'rb');st=os.fstat(f.fileno());key=(st.st_dev,st.st_ino)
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
 if not ready:print('OAK_FILE_STREAM_READY',flush=True);ready=True
 if select.select([sys.stdin],[],[],.05)[0]:break
for f,_ in handles.values():f.close()
"""

def follow(name):
    os.environ.pop('SSHPASS', None)
    os.environ.pop('OAK_SSH_CREDENTIALS', None)
    ended = threading.Event()
    children = set()
    threads = []
    readiness = []
    guard = threading.Lock()
    output_lock = threading.Lock()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: ended.set())
    file = state_path(name)
    pid = os.getpid()
    # Claim the slot only after the old reader removes its record. Its cleanup
    # never takes this lock, so a waiting handoff cannot deadlock with Stop.
    with console_lock(name):
        if ended.is_set():
            return
        stop_current(name)
        temporary = file.with_name(f'.{file.name}.{pid}.tmp')
        try:
            temporary.write_text(json.dumps({'pid': pid, 'birth': birth(pid)}))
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
                    reader = subprocess.Popen(
                        args, stdin=subprocess.PIPE if input_pipe else subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                    )
                    children.add(reader)
                    if not input_pipe:
                        connected.set()
                try:
                    with reader.stdout:
                        for line in iter(reader.stdout.readline, b''):
                            if input_pipe and b'OAK_FILE_STREAM_READY' in line:
                                connected.set()
                                continue
                            message = line.decode(errors='replace').rstrip()
                            with output_lock:
                                print(f'[{name}/{label}] {message}', flush=True)
                finally:
                    finish_reader(reader)
                    with guard:
                        children.discard(reader)
                ended.wait(1)  # Reattach after a normal service/container restart.

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        threads.append(thread)
    try:
        c=OWNED[name]
        if c.get('worker'):
            unit='netmanager' if name=='NetManager' else 'nodeengine'
            debug=Path('/run/oakestra-worker-debug.json')
            selected=debug.exists() and json.loads(debug.read_text()).get('component')==name
            if selected:
                print('Debug stdout/stderr (including Go logger output) appears in DEBUG CONSOLE.',flush=True)
            else:
                stream('journal',['journalctl','--follow','--no-pager','--output=short-iso','-n','30','-u',unit])
                # The lab's installed units append their stdout/stderr to these files.
                paths=[p for p in ('/var/log/oakestra/'+unit+'.log',) if Path(p).exists()]
                if paths:stream('file',['tail','-n','30','-F',*paths])
        else:
            stream('container',['docker','logs','--follow','--timestamps','--tail','40',name])
            if c.get('log_files'):
                stream('file',['docker','exec','-i',name,'/usr/local/bin/python','-u','-c',FILE_READER,*c['log_files']],True)
        deadline = time.monotonic() + 15
        while not all(event.is_set() for event in readiness) and not ended.wait(.1):
            if time.monotonic() >= deadline:
                raise RuntimeError('Log reader did not become ready')
        if not ended.is_set():
            print('OAK_CONSOLE_READY '+name, flush=True)
            ended.wait()
    finally:
        ended.set()
        with guard:
            readers = tuple(children)
        for reader in readers:
            finish_reader(reader)
        for thread in threads:
            thread.join(timeout=1)
        try:
            if json.loads(file.read_text()).get('pid') == pid:
                file.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        print('OAK_CONSOLE_STOPPED '+name, flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('follow','stop','restore'));p.add_argument('component',choices=OWNED)
    a=p.parse_args()
    if a.action=='follow':follow(a.component);return
    try:
        stop(a.component)
    except (RuntimeError, OSError, ValueError) as error:
        if a.action != 'restore':
            raise
        print(f'OAK: could not stop the log viewer ({error}). Restoring the service.', file=sys.stderr)
    if a.action=='restore':
        helper = 'worker.py' if OWNED[a.component].get('worker') else 'manager.py'
        restored = subprocess.run(['python3', str(GUIDE/'helpers/linux'/helper), 'restore', a.component])
        if restored.returncode:
            raise SystemExit(restored.returncode)

if __name__=='__main__':main()
