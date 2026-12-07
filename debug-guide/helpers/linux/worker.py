#!/usr/bin/env python3
"""Coordinate one worker debug session without replacing installed binaries."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
STATE = Path('/run/oakestra-worker-debug.json')
DROPIN = Path('/run/systemd/system/netmanager.service.d/99-oakestra-vscode-debug.conf')
RELEASE_STATE = Path.home() / '.cache/oakestra-debug' / ROOT.name / 'worker-release.json'
def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)
def active(service):
    return subprocess.run(['systemctl', 'is-active', '--quiet', service]).returncode == 0
def restore():
    if not STATE.exists():
        print('No active worker debug session')
        return
    state = json.loads(STATE.read_text())
    # A launch session must have ended before postDebugTask calls this.
    if state['component'] == 'NetManager':
        run('systemctl', 'stop', 'nodeengine')
        run('systemctl', 'stop', 'netmanager')
        DROPIN.unlink(missing_ok=True)
        run('systemctl', 'daemon-reload')
    if state['netmanager']:
        run('systemctl', 'start', 'netmanager')
    if state['nodeengine']:
        run('systemctl', 'restart', 'nodeengine')
    STATE.unlink()
    print('Installed worker services restored; no installed binary was changed')
def resume():
    # NetManager must create its registration socket before NodeEngine starts.
    # Editor startup or an early breakpoint may take longer than one minute.
    while STATE.exists():
        if not STATE.exists():
            return
        state = json.loads(STATE.read_text())
        if state['component'] != 'NetManager':
            return
        if Path('/etc/netmanager/netmanager.sock').is_socket():
            # NodeEngine is a required peer even if its previous attempt failed.
            run('systemctl', 'start', 'nodeengine')
            print('NodeEngine started for the prepared NetManager debugger', flush=True)
            try:
                owner_inode = STATE.stat().st_ino
            except FileNotFoundError:
                return
            watch_debugger(owner_inode)
            return
        time.sleep(0.4)

def watch_debugger(owner_inode):
    """Recover when closing the editor skips its postDebugTask."""
    binary = str(ROOT / 'debug-guide/.runtime/NetManager')
    last_seen = time.monotonic()
    def same_owner():
        try: return STATE.stat().st_ino == owner_inode
        except FileNotFoundError: return False
    while same_owner():
        alive = False
        for process in Path('/proc').glob('[0-9]*/exe'):
            try:
                if os.readlink(process).removesuffix(' (deleted)') == binary:
                    alive = True
                    break
            except OSError:
                pass
        if alive:
            last_seen = time.monotonic()
        elif time.monotonic() - last_seen > 5:
            with open('/run/oakestra-worker-debug.lock', 'w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if same_owner():
                    print('Debugger target exited; restoring worker services', flush=True)
                    restore()
            run(sys.executable, str(ROOT / 'debug-guide/helpers/linux/console.py'),
                'stop', 'NetManager')
            return
        time.sleep(0.5)

def prepare(component):
    if STATE.exists():
        raise RuntimeError('Another worker debug session exists; stop it and run restore first')
    for config in ('/etc/oakestra/conf.json', '/etc/netmanager/netcfg.json'):
        if not Path(config).is_file():
            raise RuntimeError('Not an installed worker: missing ' + config)
    if component=='nodeengined' and (ROOT/'debug-guide/helpers/linux/migrate-worker-config.py').exists():
        run(sys.executable,str(ROOT/'debug-guide/helpers/linux/migrate-worker-config.py'))
    state = {'component': component, 'nodeengine': active('nodeengine'), 'netmanager': active('netmanager')}
    if component == 'NetManager':
        status = subprocess.run(['systemctl', 'is-enabled', 'netmanager'], capture_output=True, text=True).stdout.strip()
        if status.startswith('masked'):
            raise RuntimeError('NetManager was already masked; preserve that state and stop')
        if DROPIN.exists():
            raise RuntimeError('A debug drop-in already exists; recover it first')
    STATE.write_text(json.dumps(state) + '\n'); STATE.chmod(0o600)
    try:
        run('systemctl', 'stop', 'nodeengine')
        if component == 'NetManager':
            run('systemctl', 'stop', 'netmanager')
            # NodeEngine unconditionally starts netmanager. A temporary idle
            # unit prevents that from launching a second NetManager binary.
            DROPIN.parent.mkdir(parents=True, exist_ok=True)
            DROPIN.write_text('[Service]\nExecStart=\nExecStart=/bin/sleep infinity\nRestart=no\n')
            run('systemctl', 'daemon-reload')
            run('systemctl', 'start', 'netmanager')
            Path('/etc/netmanager/netmanager.sock').unlink(missing_ok=True)
            RELEASE_STATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            logfile = RELEASE_STATE.parent / 'worker-resume.log'
            with logfile.open('ab') as output:
                logfile.chmod(0o600)
                subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'resume'],
                                 start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=output)
    except BaseException:
        restore()
        raise
    print(component + ': ready for VS Code launch')

def source_digest(component):
    module = ROOT / ('node-net-manager' if component == 'NetManager' else 'go_node_engine')
    h = hashlib.sha256()
    for p in sorted(module.rglob('*')):
        if p.is_file() and p.suffix in ('.go','.mod','.sum','.h','.c') and 'bin' not in p.parts:
            h.update(str(p.relative_to(module)).encode());h.update(p.read_bytes())
    return h.hexdigest()

def install_cli(component):
    cli='NetManager' if component=='NetManager' else 'NodeEngine'
    binary=ROOT/'debug-guide/.runtime/release'/cli
    if not binary.exists():return False
    target=Path('/usr/local/bin')/cli
    content='#!/usr/bin/env bash\n# Oakestra source development CLI\nexec '+shlex.quote(str(binary))+' "$@"\n'
    if target.exists() and target.read_bytes()!=content.encode():
        if b'# Oakestra source development CLI' not in target.read_bytes()[:128]:
            backup=Path.home()/'.cache/oakestra-debug'/ROOT.name/('previous-local-'+cli)
            backup.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            if not backup.exists():backup.write_bytes(target.read_bytes());backup.chmod(0o700)
    target.write_text(content);target.chmod(0o755)
    return True

def release(component, ensure=False):
    if STATE.exists():
        raise RuntimeError('Stop the active worker debugger and run restore before deploying release')
    if component=='nodeengined' and (ROOT/'debug-guide/helpers/linux/migrate-worker-config.py').exists():
        report=json.loads(subprocess.check_output([sys.executable,str(ROOT/'debug-guide/helpers/linux/migrate-worker-config.py')]))
        if report['changed']:
            print('Migrated legacy runtime config fields; original config backed up')
            ensure=False
    service = 'netmanager' if component == 'NetManager' else 'nodeengine'
    checksum = source_digest(component)
    saved = json.loads(RELEASE_STATE.read_text()) if RELEASE_STATE.exists() else {}
    if not install_cli(component):ensure=False
    if ensure and saved.get(component) == checksum and active(service):
        print(component + ': source release already current');return
    run('bash', str(ROOT / 'debug-guide/helpers/linux/build-worker.sh'), component, 'release')
    install_cli(component)
    binary = ROOT / 'debug-guide/.runtime/release' / component
    run('systemctl','stop','nodeengine')
    if component == 'NetManager':run('systemctl','stop','netmanager')
    dropin = Path('/etc/systemd/system') / (service + '.service.d/90-oakestra-source.conf')
    dropin.parent.mkdir(parents=True,exist_ok=True)
    dropin.write_text('[Service]\nExecStart=\nExecStart=' + str(binary) + '\n')
    run('systemctl','daemon-reload')
    if component == 'NetManager':run('systemctl','start','netmanager')
    run('systemctl','start','nodeengine')
    saved[component] = checksum
    RELEASE_STATE.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    RELEASE_STATE.write_text(json.dumps(saved));RELEASE_STATE.chmod(0o600)
    print(component + ': optimized source release running')
def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['prepare', 'restore', 'resume', 'release', 'ensure'])
    p.add_argument('component', nargs='?', choices=['NetManager', 'nodeengined'])
    a = p.parse_args()
    if os.geteuid() != 0:
        p.error('Run as root on a worker')
    if a.action == 'resume':
        resume(); return
    with open('/run/oakestra-worker-debug.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.action == 'restore': restore()
        elif a.action in ('release','ensure') and a.component: release(a.component,a.action=='ensure')
        elif a.component: prepare(a.component)
        else: p.error('prepare requires a component')
if __name__ == '__main__':
    main()
