#!/usr/bin/env python3
"""VS Code prelaunch: ensure peer releases, then deploy only the selected debugger."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / 'debug-guide'
INVENTORY = json.loads((GUIDE / 'servers.json').read_text())
MY_HOST = next((h for h in INVENTORY if h['hostname'].lower() == socket.gethostname().lower()), None)

def manifests():
    result = []
    for file in list(ROOT.parent.glob('*/debug-guide/components.json')) + list(ROOT.parent.glob('*/debug-guide/worker-components.json')):
        for name, c in json.loads(file.read_text()).items():
            result.append((file.parent.parent, name, c))
    return sorted(result, key=lambda x: (x[2].get('order', 50), x[1]))

def run(*cmd, **kwargs): return subprocess.run(cmd, check=True, **kwargs)

def ready(name, c):
    url = c.get('health_url')
    if not url: return
    for _ in range(120):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                body = r.read()
                if c.get('requires_root_registration') and not json.loads(body).get('connected_to_root'):
                    time.sleep(.5);continue
            return
        except urllib.error.HTTPError as exc:
            if exc.code < 500: return
        except (OSError, ValueError): pass
        time.sleep(.5)
    raise RuntimeError(name + ' did not become ready: ' + url)

def ensure_local(skip=None):
    if not MY_HOST: raise RuntimeError('Hostname is absent from servers.json')
    for repo, name, c in manifests():
        if c['role'] != MY_HOST['role']: continue
        if skip==name and repo==ROOT:
            print(name+': keep current release until the selected debugger starts',flush=True)
            continue
        script = 'worker.py' if c.get('worker') else 'manager.py'
        run('python3',str(repo/'debug-guide/scripts'/script),'ensure',name)
        ready(name,c)

def ssh(host, arguments):
    password = os.environ.get('SSHPASS')
    if not password: raise RuntimeError('Enter the root password in the VS Code prompt; it is not saved')
    # Password is inherited through the environment, never interpolated into a
    # shell command, written to disk or printed in task output.
    command = shlex.join(arguments)
    run('sshpass','-e','ssh','-o','StrictHostKeyChecking=yes',
        '-o','PreferredAuthentications=password,keyboard-interactive',
        '-o','PubkeyAuthentication=no','-o','ConnectTimeout=10',
        '-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3',
        '-o','UserKnownHostsFile='+str(GUIDE/'known_hosts'),
        'root@'+host['ip'],command)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['debug','release','ensure-local','plan'])
    p.add_argument('component',nargs='?')
    p.add_argument('--console',action='store_true',help='Follow program/service logs for the VS Code launch')
    a=p.parse_args()
    if a.console:print('OAK_CONSOLE_STARTING',flush=True)
    if not MY_HOST: p.error('Open this workspace through Remote SSH on a listed server')
    if a.action=='ensure-local':ensure_local();return
    owned=json.loads((GUIDE/'components.json').read_text()); owned.update(json.loads((GUIDE/'worker-components.json').read_text()))
    if a.component not in owned:p.error('Choose a component from this project')
    c=owned[a.component]
    if c['role'] != MY_HOST['role']:p.error('This component belongs on a '+c['role']+' host')
    if a.action=='plan':
        print(json.dumps({'selected':a.component,'host':MY_HOST['alias'],'phases':['root','cluster','worker'],
                          'peer_mode':'source release','selected_mode':'debug or release'},indent=2));return
    if not os.environ.get('SSHPASS'):p.error('Enter the lab root password; no services have been changed')
    # Root first, then cluster controllers, then workers. A selected component
    # still runs in release during dependency preparation, before it is swapped
    # for its debugger. Peers remain ordinary running services.
    for role in ('root','cluster','worker'):
        hosts=[h for h in INVENTORY if h['role']==role]
        def deploy(host):
            if host['alias']==MY_HOST['alias']:ensure_local(a.component if a.action=='debug' else None)
            else:ssh(host,['python3',str(GUIDE/'scripts/lab-run.py'),'ensure-local'])
        with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(deploy,hosts))
    if c.get('worker'):
        if a.action=='debug':
            run('bash',str(GUIDE/'scripts/build-worker.sh'),a.component)
            run('python3',str(GUIDE/'scripts/worker.py'),'prepare',a.component)
        else:run('python3',str(GUIDE/'scripts/worker.py'),'release',a.component)
    else:
        run('python3',str(GUIDE/'scripts/manager.py'),'start' if a.action=='debug' else 'baseline',a.component)
        if a.action=='release':ready(a.component,c)
    print('OAK: '+a.component+' is ready in '+a.action+' mode',flush=True)
    if a.console:
        os.environ.pop('SSHPASS',None)
        os.execv(sys.executable,[sys.executable,str(GUIDE/'scripts/console.py'),'follow',a.component])

if __name__=='__main__':main()
