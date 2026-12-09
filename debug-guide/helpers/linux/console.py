#!/usr/bin/env python3
"""Stream a selected component's container/file/systemd logs into a VS Code task."""
import argparse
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

def state_path(name):return CACHE/(name+'.json')

def stop(name):
    file=state_path(name)
    if not file.exists():return
    record=json.loads(file.read_text());pid=record['pid']
    if birth(pid)==record['birth']:
        args=Path('/proc',str(pid),'cmdline').read_bytes().split(b'\0')
        cwd=Path('/proc',str(pid),'cwd').resolve()
        if not any(a and (cwd/os.fsdecode(a)).resolve()==Path(__file__).resolve() for a in args):
            raise RuntimeError('Console PID identity changed; left untouched')
        os.kill(pid,signal.SIGTERM)
        for _ in range(60):
            if not file.exists():return
            time.sleep(.1)
        raise RuntimeError('Previous console did not stop')
    file.unlink(missing_ok=True)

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
    os.environ.pop('SSHPASS',None)
    os.environ.pop('OAK_SSH_CREDENTIALS',None)
    CACHE.mkdir(parents=True,exist_ok=True,mode=0o700)
    stop(name)
    file=state_path(name);file.write_text(json.dumps({'pid':os.getpid(),'birth':birth(os.getpid())}));file.chmod(0o600)
    ended=threading.Event();children=[];threads=[];readiness=[];guard=threading.Lock()
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,lambda *_:ended.set())
    def stream(label,args,input_pipe=False):
        connected=threading.Event();readiness.append(connected)
        def read():
            while not ended.is_set():
                with guard:
                    if ended.is_set():return
                    p=subprocess.Popen(args,stdin=subprocess.PIPE if input_pipe else subprocess.DEVNULL,
                                       stdout=subprocess.PIPE,stderr=subprocess.STDOUT,bufsize=0)
                    children.append(p)
                    if not input_pipe:connected.set()
                for line in iter(p.stdout.readline,b''):
                    if input_pipe and b'OAK_FILE_STREAM_READY' in line:connected.set();continue
                    with guard:print('['+name+'/'+label+'] '+line.decode(errors='replace').rstrip(),flush=True)
                ended.wait(1)  # Reattach after a normal service/container restart.
        t=threading.Thread(target=read,daemon=True);t.start();threads.append(t)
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
        if not all(event.wait(15) for event in readiness):raise RuntimeError('Log reader did not become ready')
        print('OAK_CONSOLE_READY '+name,flush=True)
        ended.wait()
    finally:
        for p in children:
            if p.stdin:
                try:p.stdin.close()
                except OSError:pass
        for p in children:
            try:p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:p.wait(timeout=3)
                except subprocess.TimeoutExpired:p.kill();p.wait()
        for t in threads:t.join(timeout=1)
        if file.exists() and json.loads(file.read_text()).get('pid')==os.getpid():file.unlink()
        print('OAK_CONSOLE_STOPPED '+name,flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('follow','stop','restore'));p.add_argument('component',choices=OWNED)
    a=p.parse_args()
    if a.action=='follow':follow(a.component);return
    stop(a.component)
    if a.action=='restore':
        helper = 'worker.py' if OWNED[a.component].get('worker') else 'manager.py'
        restored = subprocess.run(['python3', str(GUIDE/'helpers/linux'/helper), 'restore', a.component])
        if restored.returncode:
            raise SystemExit(restored.returncode)

if __name__=='__main__':main()
