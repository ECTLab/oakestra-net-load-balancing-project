#!/usr/bin/env python3
"""Build a component, temporarily replace its container, and restore the original.

Run on the target Linux host through Remote SSH. Docker state and inherited
environment variables stay in a private directory outside Git.
"""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
COMPONENTS = json.loads((ROOT / 'debug-guide/config/components.json').read_text())
CACHE = Path.home() / '.cache/oakestra-debug' / ROOT.name

PYTHON_CHECK = r'''
import ast, inspect, json, sys, traceback
from pathlib import Path

config = json.load(sys.stdin)
root = Path('/workspace')
errors = 0
count = 0

def error(path, line, message, column=1):
    global errors
    errors += 1
    try: path = str(Path(config['display_root']) / Path(path).relative_to(root))
    except ValueError: path = str(path)
    print(f'OAK_ERROR {path}:{line}:{column}: {message}', file=sys.stderr, flush=True)

for folder in config['folders']:
    for path in sorted((root / folder).rglob('*.py')):
        if any(part in ('.venv', '__pycache__', '.git', 'node_modules') for part in path.parts):
            continue
        try:
            compile(path.read_bytes(), str(path), 'exec')
            count += 1
        except SyntaxError as exc:
            error(path, exc.lineno or 1, exc.msg, exc.offset or 1)
if errors:
    raise SystemExit(1)

source = root / config['source']
if (source / 'algorithms/types.py').is_file() and (source / 'algorithms/__init__.py').is_file():
    sys.path.insert(0, str(source))
    try:
        from algorithms import default
        from algorithms.types import Algorithm
        cls = type(default)
        path = Path(inspect.getsourcefile(cls))
        line = inspect.getsourcelines(cls)[1]
        node = next(n for n in ast.walk(ast.parse(path.read_bytes()))
                    if isinstance(n, ast.ClassDef) and n.name == cls.__name__ and n.lineno == line)
        required = {name: value for name, value in vars(Algorithm).items()
                    if not name.startswith('_') and callable(value)}
        def deferred_callback(value):
            # These hooks are called synchronously. Returning a coroutine or
            # generator would otherwise leave its body unexecuted.
            candidates = [value]
            if not inspect.isroutine(value):
                candidates.append(getattr(value, '__call__', None))
            return any(inspect.iscoroutinefunction(fn) or inspect.isgeneratorfunction(fn)
                       or inspect.isasyncgenfunction(fn) for fn in candidates)

        seen = set()
        for method in node.body:
            if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # A property setter/deleter intentionally reuses its property name.
                accessor = any(isinstance(d, ast.Attribute) and d.attr in ('setter', 'deleter')
                               for d in method.decorator_list)
                if method.name in seen and not accessor:
                    error(path, method.lineno, f'duplicate method {cls.__name__}.{method.name}')
                seen.add(method.name)
        for name, prototype in required.items():
            actual = getattr(default, name, None)
            if not callable(actual):
                error(path, line, f'{cls.__name__} is missing required method {name}')
                continue
            if deferred_callback(actual):
                error(path, line, f'{cls.__name__}.{name} must be a synchronous callback, not async/generator')
                continue
            parameters = list(inspect.signature(prototype).parameters.values())[1:]
            args = [None for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
            kwargs = {p.name: None for p in parameters if p.kind == p.KEYWORD_ONLY}
            try: inspect.signature(actual).bind(*args, **kwargs)
            except TypeError as exc:
                error(path, line, f'incompatible method {cls.__name__}.{name}: {exc}')

        parents = {child: parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)}
        def self_attribute(value, name):
            return (isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name)
                    and value.value.id == 'self' and value.attr == name)

        def optional_guard(test, name):
            if self_attribute(test, name):
                return True
            if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
                return any(optional_guard(value, name) for value in test.values)
            if (isinstance(test, ast.Call) and isinstance(test.func, ast.Name)
                    and test.func.id == 'callable' and len(test.args) == 1):
                return self_attribute(test.args[0], name)
            return (isinstance(test, ast.Compare) and len(test.ops) == 1
                    and isinstance(test.ops[0], ast.IsNot) and self_attribute(test.left, name)
                    and isinstance(test.comparators[0], ast.Constant)
                    and test.comparators[0].value is None)

        def guarded(call, name):
            child = call
            while child in parents:
                parent = parents[child]
                if isinstance(parent, ast.If) and child in parent.body and optional_guard(parent.test, name):
                    return True
                child = parent
            return False

        for call in ast.walk(node):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == 'self'):
                continue
            name = call.func.attr
            actual = getattr(default, name, None)
            if actual is None and hasattr(default, name) and guarded(call, name):
                continue
            if not callable(actual):
                error(path, call.lineno, f'callback self.{name} is missing or not callable')
                continue
            if deferred_callback(actual):
                error(path, call.lineno, f'callback self.{name} must be synchronous')
                continue
            # Expanded arguments are determined at runtime, so do not invent a signature.
            if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
                continue
            try:
                signature = inspect.signature(actual)
            except (TypeError, ValueError):
                continue
            try:
                signature.bind(*[None] * len(call.args), **{kw.arg: None for kw in call.keywords})
            except TypeError as exc:
                error(path, call.lineno, f'incompatible call self.{name}: {exc}')
    except Exception as exc:
        traceback.print_exc()
        error(source / 'algorithms/__init__.py', 1, f'algorithm import/check failed: {type(exc).__name__}: {exc}')
if errors:
    raise SystemExit(1)
print(f"OAK: {config['component']} Python compilation and algorithm contract passed ({count} files)", flush=True)
'''

def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

def inspect(name):
    p = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True)
    return json.loads(p.stdout)[0] if p.returncode == 0 else None

def private_json(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')
    path.chmod(0o600)

def paths(name):
    folder = CACHE / name
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.chmod(0o700)
    return folder, folder / 'state.json', folder / 'compose.json'

def digest(name):
    c = COMPONENTS[name]
    folders = [ROOT / c['source']]
    files = []
    if c.get('package'):
        folders.append(ROOT / 'libraries')
        files += [ROOT / 'pyproject.toml', ROOT / 'uv.lock']
    for directory in folders:
        files += [p for p in directory.rglob('*') if p.is_file() and p.suffix in
                  ('.py','.go','.mod','.sum','.proto','.toml','.lock','.txt','.json','.yaml','.yml','.h','.c')
                  and not any(x in p.parts for x in ('.venv','__pycache__','.git','node_modules','bin'))
                  and '_pb2' not in p.name]
    h = hashlib.sha256()
    h.update(json.dumps(c,sort_keys=True).encode())
    h.update(Path(__file__).read_bytes())
    if c.get('language')!='go':
        h.update((ROOT/'debug-guide/images'/('Dockerfile.legacy-debug' if c.get('legacy') else 'Dockerfile.debug')).read_bytes())
    for p in sorted(set(files)):
        h.update(str(p.relative_to(ROOT)).encode());h.update(p.read_bytes())
    return h.hexdigest()

def compose(file, *args):
    prefix = 'oaksource-' if file.name == 'source-compose.json' else 'oakdebug-'
    run('docker', 'compose', '-p', prefix + ROOT.name.replace('-load-balancing-project', ''),
        '-f', str(file), *args, env=dict(os.environ,COMPOSE_IGNORE_ORPHANS='true'))

def snapshot_cache(name):
    if name != 'cluster_service_manager':
        return None
    current = inspect(name)
    if not current or not current['State']['Running']:
        return None  # cold start after the explicit, backed-up lab reset
    code = ('from pymongo import MongoClient; from bson import BSON; import os,sys; '
            'c=MongoClient(os.environ["CLUSTER_MONGO_URL"],int(os.environ["CLUSTER_MONGO_PORT"])); '
            'sys.stdout.buffer.write(BSON.encode({"documents":list(c.jobs.jobs.find()),'
            '"indexes":list(c.jobs.jobs.list_indexes())}))')
    return base64.b64encode(subprocess.check_output(['docker', 'exec', name, 'python', '-c', code])).decode()

def cache_ready(name):
    try:
        urllib.request.urlopen('http://127.0.0.1:10110/__oak_cache_ready__', timeout=.5).close()
        return True
    except urllib.error.HTTPError:
        return True  # a 404 proves that application initialization finished
    except OSError:
        return False

def write_cache(name, state):
    if not state.get('cache'):
        return
    code = ('from pymongo import MongoClient; from bson import BSON; import os,sys; '
            'c=MongoClient(os.environ["CLUSTER_MONGO_URL"],int(os.environ["CLUSTER_MONGO_PORT"])); '
            'd=BSON(sys.stdin.buffer.read()).decode(); '
            '[c.jobs.jobs.replace_one({"_id":x["_id"]},x,upsert=True) for x in d["documents"]]; '
            '[c.jobs.jobs.create_index(list(x["key"].items()),**{k:v for k,v in x.items() if k not in ("v","ns","key")}) '
            'for x in d.get("indexes",[]) if x.get("name")!="_id_"]')
    run('docker', 'exec', '-i', name, 'python', '-c', code, input=base64.b64decode(state['cache']))

def reseed_debug_cache(name):
    folder, statefile, _ = paths(name)
    for _ in range(1200):
        if not statefile.exists(): return
        if cache_ready(name):
            with (folder / 'lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if statefile.exists():
                    current = inspect(name)
                    if current and current['Config'].get('Labels', {}).get('oak.debug') == 'true':
                        write_cache(name, json.loads(statefile.read_text()))
            return
        time.sleep(.5)

def refresh_auth(debug_wait=False):
    folder,statefile,_=paths('jwt_generator')
    for _ in range(1200 if debug_wait else 120):
        if debug_wait and not statefile.exists():return
        try:
            with urllib.request.urlopen('http://127.0.0.1:10011/health',timeout=.5) as response:
                if response.status==200:break
        except OSError:pass
        time.sleep(.5)
    else:raise RuntimeError('JWT generator did not become ready')
    with (folder/'auth-refresh.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        with urllib.request.urlopen('http://127.0.0.1:10011/key',timeout=5) as response:
            fingerprint=hashlib.sha256(response.read()).hexdigest()
        stamp=folder/'last-auth-key.sha256'
        if stamp.exists() and stamp.read_text()==fingerprint:return
        for dependent in ('system_manager','root_service_manager'):
            current=inspect(dependent)
            if current and current['State']['Running'] and current['Config'].get('Labels',{}).get('oak.source')=='true':
                run('docker','restart','--timeout','5',dependent)
        stamp.write_text(fingerprint);stamp.chmod(0o600)

def validate_python(name, image):
    c = COMPONENTS[name]
    python = '/oakestra/.venv/bin/python' if c.get('package') else '/usr/local/bin/python'
    folders = [c['source']] + (['libraries'] if c.get('package') else [])
    # No application entry point, network, database initialization or listener
    # is started. Check with the same interpreter/dependencies as deployment.
    run('docker', 'run', '--rm', '-i', '--network', 'none', '--read-only',
        '--tmpfs', '/tmp', '-v', str(ROOT) + ':/workspace:ro', '-w', '/tmp',
        '--entrypoint', python, image, '-B', '-c', PYTHON_CHECK,
        input=json.dumps({'component': name, 'source': c['source'],
                          'folders': folders, 'display_root': str(ROOT)}),
        text=True, timeout=120)

def build(name, release=False):
    c = COMPONENTS[name]
    deployed = inspect(name)
    if not deployed:
        raise RuntimeError('Existing lab container required to supply the Python runtime image')
    source_state = paths(name)[0] / 'source-state.json'
    runtime = json.loads(source_state.read_text()).get('image', deployed['Image']) if source_state.exists() else deployed['Image']
    base = 'oakdev/' + name + ':runtime-' + runtime.split(':')[-1][:12]
    run('docker', 'tag', runtime, base)  # immutable local runtime, no pull
    if c.get('language') == 'go':
        output = ROOT / ('debug-guide/.runtime/release/scheduler' if release else 'debug-guide/.runtime/scheduler')
        output.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, CGO_ENABLED='0')
        flags = [] if release else ['-gcflags=all=-N -l']
        run('/usr/local/bin/go', 'build', *flags, '-o', str(output), './cmd',
            cwd=ROOT / 'scheduler', env=env)
        if not Path('/usr/local/bin/dlv').exists():
            raise RuntimeError('Install static Delve: CGO_ENABLED=0 GOBIN=/usr/local/bin go install github.com/go-delve/delve/cmd/dlv@latest')
        return base
    image = 'oakdev/' + name + ':debug'
    dockerfile = 'Dockerfile.legacy-debug' if c.get('legacy') else 'Dockerfile.debug'
    args = ['docker', 'build', '--build-arg', 'BASE_IMAGE=' + base, '-t', image,
            '-f', str(ROOT / ('debug-guide/images/' + dockerfile))]
    if c.get('package'):
        args += ['--build-arg', 'PACKAGE=' + c['distribution'], '--build-arg', 'MODULE=' + c['package'], '--build-arg', 'APP=' + c['source'].removesuffix('/src')]
    run(*args, str(ROOT / c['context']))
    # The UV Dockerfiles generate protobuf modules during their build. Mirror
    # these ignored artifacts into the mounted source package, from THIS build.
    if c.get('package'):
        src = c['source'] + '/' + c['package'] + '/proto'
        code = ('import pathlib,shutil; '
                'src=pathlib.Path("/oakestra/.venv/lib/python3.10/site-packages/' + c['package'] + '/proto"); '
                'dst=pathlib.Path("/workspace/' + src + '"); '
                'dst.mkdir(parents=True,exist_ok=True); '
                '[shutil.copy2(p,dst/p.name) for p in src.glob("*_pb2*") if p.is_file()]')
        run('docker', 'run', '--rm', '-v', str(ROOT) + ':/workspace',
            '--entrypoint', '/oakestra/.venv/bin/python', image, '-c', code)
    validate_python(name, image)
    return image

def restore(name, session_id=None):
    folder, statefile, file = paths(name)
    if not statefile.exists():
        print(name + ': no active replacement')
        return
    state = json.loads(statefile.read_text())
    if session_id is not None and state.get('session_id') != session_id:
        print(name + ': recovery request belongs to a different session')
        return
    current = inspect(name)
    backup = inspect(state['backup'])
    if current and current['Id'] == state['id'] and not backup:
        if state.get('restart'):
            run('docker','update','--restart',state['restart'],name)
        if state['was_running']:
            run('docker', 'start', name)
            if state.get('cache'):
                for _ in range(60):
                    if cache_ready(name): break
                    time.sleep(.5)
                else: raise RuntimeError('Original manager did not become ready; recovery state retained')
                write_cache(name, state)
        statefile.unlink()
        file.unlink(missing_ok=True)
        print(name + ': original container retained')
        return
    # Confirm the original can be restored before removing the replacement.
    if not backup or backup['Id'] != state['id']:
        raise RuntimeError('Original container is missing or changed; state was retained')
    if current:
        labels = current['Config'].get('Labels') or {}
        if labels.get('oak.debug') != 'true':
            raise RuntimeError('Refusing to remove a container without the oak.debug label')
        if state.get('session_id') and labels.get('oak.debug.session') != state['session_id']:
            raise RuntimeError('The container belongs to a different debug session')
        logs = subprocess.run(['docker', 'logs', '--tail', '300', name], capture_output=True)
        logfile = folder / 'last-debug.log'
        logfile.write_bytes(logs.stdout + logs.stderr)
        logfile.chmod(0o600)
        run('docker', 'rm', '-f', name)
    run('docker', 'rename', state['backup'], name)
    if state.get('restart'):
        run('docker','update','--restart',state['restart'],name)
    if state['was_running']:
        run('docker', 'start', name)
        if state.get('cache'):
            for _ in range(60):
                if cache_ready(name): break
                time.sleep(.5)
            else: raise RuntimeError('Original manager did not become ready; recovery state retained')
            write_cache(name, state)
        if name=='jwt_generator':refresh_auth()
    statefile.unlink()
    # This file contains inherited environment values, so remove it after use.
    file.unlink(missing_ok=True)
    print(name + ': original container restored')

def start(name, baseline=False, session_id=None):
    c = COMPONENTS[name]
    folder, statefile, file = paths(name)
    # A second window must not take over an existing or interrupted session.
    # Explicit Stop/restore is the only operation that releases its ownership.
    current = inspect(name)
    if statefile.exists() or (current and current['Config'].get('Labels', {}).get('oak.debug') == 'true'):
        raise RuntimeError(name + ': a debugger owns this component; Stop it or run restore first')
    # Build and validate before stop/rename/recreate touches a service.
    image = build(name, release=baseline)
    repeat_baseline = False
    if baseline:
        statefile = folder / 'source-state.json'
        file = folder / 'source-compose.json'
        repeat_baseline = statefile.exists()
    old = inspect(name)
    if not old:
        raise RuntimeError('Existing container ' + name + ' is required on this host')
    if old['Config'].get('Labels', {}).get('oak.debug') == 'true':
        raise RuntimeError('Untracked debug container exists; recover it before starting')
    if not baseline:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:
                probe.bind(('127.0.0.1', c['debug_port']))
            except OSError as exc:
                raise RuntimeError('Debug port is already in use') from exc
    mode = old['HostConfig']['NetworkMode']
    if mode in ('host', 'none') or mode.startswith('container:'):
        raise RuntimeError('This guide requires a bridge-network container')
    nets = old['NetworkSettings']['Networks']
    env = dict(x.split('=', 1) for x in old['Config'].get('Env', []))
    env.update({'FLASK_DEBUG': 'False', 'PYDEVD_USE_FRAME_EVAL': 'NO',
                'PYTHONUNBUFFERED': '1'})
    env['PYTHONPATH'] = '/opt/oak-debugpy:/workspace/' + c['source']
    if c.get('package'):
        env['PATH'] = '/oakestra/.venv/bin:' + env.get('PATH', '/usr/local/bin:/usr/bin:/bin')
        env['PYTHONPATH'] += ':/workspace/libraries/oakestra-utils/src:/workspace/libraries/resource-abstractor-client/src'
    ports = []
    for target, bindings in (old['HostConfig'].get('PortBindings') or {}).items():
        port, protocol = target.split('/')
        for binding in bindings or []:
            ports.append({'target': int(port), 'published': binding['HostPort'],
                          'host_ip': binding.get('HostIp') or '0.0.0.0', 'protocol': protocol})
    isgo = c.get('language') == 'go'
    if not baseline:
        ports.append({'target': 2345 if isgo else 5678, 'published': str(c['debug_port']), 'host_ip': '127.0.0.1'})
    volumes = []
    for mount in old.get('Mounts', []):
        if mount['Type'] not in ('bind', 'volume'):
            raise RuntimeError('Unsupported mount type: ' + mount['Type'])
        volumes.append({'type': 'bind' if mount['Type'] == 'bind' else 'volume',
                        'source': mount['Source'] if mount['Type'] == 'bind' else mount['Name'],
                        'target': mount['Destination'], 'read_only': not mount['RW']})
    volumes.append({'type': 'bind', 'source': str(ROOT), 'target': '/workspace', 'read_only': True})
    if isgo:
        volumes += [{'type':'bind','source':str(ROOT),'target':str(ROOT),'read_only':True},
                    {'type':'bind','source':'/usr/local/bin/dlv','target':'/opt/oak-dlv','read_only':True}]
    python = '/oakestra/.venv/bin/python' if c.get('package') else '/usr/local/bin/python'
    chosen = c.get('release_entry',c['entry']) if baseline else c['entry']
    chosen = [arg.format(port=env.get('MY_PORT','10000')) for arg in chosen]
    entry = chosen if c.get('package') or chosen[0] == '-m' else ['/workspace/' + c['source'] + '/' + chosen[0]] + chosen[1:]
    command = [python] + entry if baseline else [python, '-m', 'debugpy', '--listen', '0.0.0.0:5678', '--wait-for-client'] + entry
    if isgo:
        command = [str(ROOT / 'debug-guide/.runtime/release/scheduler')] if baseline else ['/opt/oak-dlv','dap','--listen=0.0.0.0:2345']
    service = {'image': image, 'container_name': name, 'restart': 'unless-stopped' if baseline else 'no', 'init':True,
               'stop_grace_period':'5s',
               'labels': {'oak.source': 'true', 'oak.source.digest': digest(name)} if baseline else {'oak.debug': 'true'}, 'environment': env,
               # A clean writable cwd prevents old flat modules in the runtime
               # image's / or /app from shadowing the mounted source packages.
               'working_dir': '/' if isgo else '/tmp', 'entrypoint': [],
               'command': command,
               'ports': ports, 'volumes': volumes,
               'networks': {n: {'aliases': sorted(set([name] + (v.get('Aliases') or [])))} for n, v in nets.items()}}
    if isgo and not baseline:
        service.update({'cap_add':['SYS_PTRACE'],'security_opt':['seccomp=unconfined']})
    if session_id:
        service['labels']['oak.debug.session'] = session_id
    spec = {'services': {name: service}, 'networks': {n: {'external': True, 'name': n} for n in nets}}
    for mount in old.get('Mounts', []):
        if mount['Type'] == 'volume':
            spec.setdefault('volumes', {})[mount['Name']] = {'external': True, 'name': mount['Name']}
    private_json(file, spec)
    compose(file, 'config', '--quiet')
    if repeat_baseline:
        if old['Config'].get('Labels',{}).get('oak.source') != 'true':
            raise RuntimeError('Current container is not the recorded source baseline')
        cache = snapshot_cache(name)
        if cache:private_json(folder/'last-release-cache.json',{'cache':cache})
        compose(file,'up','-d','--no-deps','--force-recreate',name)
        if cache:
            for _ in range(60):
                if cache_ready(name):break
                time.sleep(.5)
            else:raise RuntimeError('Release manager did not become ready; cache snapshot retained')
            write_cache(name,{'cache':cache})
        if name=='jwt_generator':refresh_auth()
        print(name + ': source release updated')
        return
    backup = name + ('.before-oak-source' if baseline else '.before-oak-debug')
    if inspect(backup):
        raise RuntimeError('A backup container already exists; refusing to overwrite it')
    state = {'backup': backup, 'id': old['Id'], 'was_running': old['State']['Running'],
             'cache': snapshot_cache(name), 'restart': old['HostConfig'].get('RestartPolicy',{}).get('Name','no') or 'no',
             'image': old['Image'], 'session_id': session_id}
    # Write recovery state before stopping anything. restore() can recover both
    # the renamed original and an interrupted replacement.
    private_json(statefile, state)
    try:
        run('docker', 'stop', '--timeout', '5', name)
        run('docker', 'rename', name, backup)
        run('docker','update','--restart','no',backup)
    except BaseException:
        restore(name)
        raise
    try:
        compose(file, 'up', '-d', '--no-deps', name)
        for _ in range(100):
            current = inspect(name)
            if not current or not current['State']['Running']:
                raise RuntimeError('Debug container exited; inspect its logs')
            if baseline:
                time.sleep(1)
                if name=='jwt_generator':refresh_auth()
                print(name + ': source baseline started; old container retained as ' + backup)
                return
            if isgo:
                log = subprocess.check_output(['docker','logs',name],stderr=subprocess.STDOUT).decode(errors='replace')
                if 'DAP server listening' in log:
                    print(name + ': Delve DAP ready on 127.0.0.1:' + str(c['debug_port']))
                    return
                time.sleep(.3)
                continue
            # Do not connect a probe to debugpy: a raw TCP client consumes its
            # first DAP connection. Check the actual container log instead.
            sockets = subprocess.run(['docker', 'exec', name, python, '-c',
                'import pathlib; print(any(":162E" in s and " 0A " in s for p in ("/proc/net/tcp","/proc/net/tcp6") for s in pathlib.Path(p).read_text().splitlines()))'],
                capture_output=True, text=True)
            if sockets.returncode == 0 and sockets.stdout.strip() == 'True':
                if name=='jwt_generator':
                    subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'refresh-auth',name],
                                     start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                if state.get('cache'):
                    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'reseed-cache', name],
                                     start_new_session=True, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print(name + ': debugpy ready on 127.0.0.1:' + str(c['debug_port']))
                return
            time.sleep(0.3)
        raise RuntimeError('Timed out waiting for debugpy')
    except BaseException:
        if baseline:
            current = inspect(name)
            if current and current['Config'].get('Labels', {}).get('oak.source') == 'true':
                run('docker','rm','-f',name)
            if inspect(backup):
                run('docker','rename',backup,name)
                if state['was_running']:run('docker','start',name)
            statefile.unlink(missing_ok=True)
            file.unlink(missing_ok=True)
        else:
            restore(name)
        raise

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'restore', 'status', 'build', 'baseline', 'ensure', 'reseed-cache', 'refresh-auth'])
    parser.add_argument('component', choices=COMPONENTS)
    parser.add_argument('--release', action='store_true', help='Use optimized Go compilation with the build action')
    parser.add_argument('--session', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.session and (args.action not in ('start', 'restore') or not re.fullmatch('[a-f0-9]{32}', args.session)):
        parser.error('A debug session must be a 32-character hexadecimal identifier')
    if args.release and args.action != 'build':
        parser.error('--release is only used with build')
    if os.geteuid() != 0:
        parser.error('Run on the target server as root')
    if args.action == 'reseed-cache':
        reseed_debug_cache(args.component)
        return
    if args.action == 'refresh-auth':
        refresh_auth(debug_wait=True);return
    folder, statefile, _ = paths(args.component)
    with (folder / 'lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == 'status':
            current = inspect(args.component)
            print(json.dumps({'component': args.component, 'running': bool(current and current['State']['Running']),
                              'debug': bool(current and current['Config'].get('Labels', {}).get('oak.debug') == 'true'),
                              'recovery_state': statefile.exists()}))
        elif args.action == 'start':
            start(args.component, session_id=args.session)
        elif args.action == 'build':
            build(args.component, release=args.release)
        elif args.action == 'baseline':
            start(args.component, baseline=True)
        elif args.action == 'ensure':
            current = inspect(args.component)
            labels = current['Config'].get('Labels',{}) if current else {}
            # Recheck under this component's existing lock. Another window may
            # have started Debug after the caller checked peer ownership.
            if statefile.exists() and labels.get('oak.debug')=='true' and current['State']['Running']:
                print(args.component + ': preserving peer debug session')
                return
            if statefile.exists() or labels.get('oak.debug')=='true':
                raise RuntimeError('An active/interrupted debugger owns this component; Stop it or run restore first')
            if labels.get('oak.source') == 'true' and labels.get('oak.source.digest') == digest(args.component):
                if not current['State']['Running']:run('docker','start',args.component)
                print(args.component + ': source release already current')
            else:
                start(args.component, baseline=True)
        else:
            restore(args.component, session_id=args.session)

if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        print('OAK: manager operation stopped; command failed (exit '
              + str(exc.returncode) + '). See the error above.', file=sys.stderr)
        sys.exit(1)
    except subprocess.TimeoutExpired:
        print('OAK: manager operation stopped; a command timed out.', file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, OSError, ValueError) as exc:
        print('OAK: manager operation stopped: ' + str(exc), file=sys.stderr)
        sys.exit(1)
