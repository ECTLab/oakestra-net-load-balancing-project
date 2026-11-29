# Debug and Release workflow

## Components owned by this project

| Profile component | Server role | Source entry point |
|---|---|---|
| `root_service_manager` | root | `root-service-manager/service-manager/service_manager.py` |
| `cluster_service_manager` | cluster | `cluster-service-manager/service-manager/service_manager.py` |
| `NetManager` | worker | `node-net-manager/NetManager.go` |

The root host is `oak-root`. Cluster code runs on `oak-cluster-a` or `oak-cluster-b`;
worker code runs on the four worker hosts. The same component can be debugged on
either cluster or any worker by opening that host's remote workspace. The runner
rejects a component selected on the wrong server role.

## Opening the ready-to-use workspace

Use [Start-Development.ps1](../Start-Development.ps1) or double-click its `.cmd`
companion on the laptop. The launcher uses its isolated Oakestra editor and opens a generated
workspace containing only this host role's profiles. Its selected component/mode
comes first on initial open. The canonical `.code-workspace` beside this guide
retains all roles and remains usable for manual selection. See [launcher options](06-launchers.md).

Laptop setup is cached after its first successful run. Opening a workspace only
checks existing tools and writes the ignored workspace; it does not install tools
or restart services. F5 reuses the prepared server toolchains and dependency caches.

## Stepping and program output

F10, F11 and Shift+F11 support line-by-line stepping. Python/Go Debug output is
redirected to Debug Console. A background task follows container/file/service logs
in Terminal and is stopped by the post-Debug restore command. Release keeps a live
log terminal open; stopping that viewer leaves the service running. Worker CLI
and Go test profiles are separate and do not restart daemons.
See [stepping and live logs](07-stepping-and-logs.md) for keys, locations and checks.

## What F5 does

[lab-run.py](scripts/lab-run.py) reads [servers.json](servers.json) and the component
manifests beside both projects. It prepares the root first, then the two clusters,
then the workers. Each project deploys its **own** components through its own helper.
The peer source checkouts stay independent; this task does not overwrite another
server's uncommitted edits or copy source files between hosts.

Unchanged, running peer releases are reused. A peer whose source digest changed is
rebuilt and restarted; a stopped peer is started. After that preparation the selected
component is rebuilt and deployed in the requested Debug or Release mode. Therefore
you do not need to manually start the other layers before debugging one layer.

The server checkout is `/opt/oakestra-dev/oakestra-net-load-balancing-project`. Edit there, not in the older
`/opt/oakestra-src` tree or a laptop `D:\` file. Apply a shared change on other hosts
through Git when needed; preparing peers does not synchronize their source.

The root password is prompted by VS Code and passed to `sshpass` **through a task
environment variable**, never a command-line password or a saved file. Peer SSH
uses the public keys in [known_hosts](known_hosts) for host verification and password
authentication. It does not install an SSH login key. Initial Remote SSH login and
the multi-server deployment task can each request the password.

Only the selected process goes under the debugger. Its dependencies run normally.
Pausing a distributed component can still delay calls that need that component;
the debugger does not remove the runtime dependencies between root, clusters and workers.
Stop an existing session before starting another workflow that touches the same service.

## Python containers

[manager.py](scripts/manager.py) builds a development image from the recorded local
runtime image. It installs this checkout's pinned requirements or frozen UV workspace.
Core UV modules use `/oakestra/.venv/bin/python` and package `-m` entry points; legacy
services keep their own requirements. This avoids mixing host Python 3.14 with the
services' Python 3.10 dependencies. [Dockerfile.debug](Dockerfile.debug) defines this
development image; production image publishing remains a separate workflow.

The selected container keeps its lab environment, bridge networks, aliases, ports
and mounts. Source is mounted read-only at `/workspace`; writable logs stay inside
the container's working directory. VS Code maps `/workspace` to the remote checkout.
The debug process waits for the client before executing service code. Flask reloaders
stay off, so they cannot create a second untracked service process.

The debug port is bound to **127.0.0.1 on the Linux host**. The Remote SSH adapter runs
on that host, so manual forwarding and public debug ports are unnecessary. The Python
port inside the container is 5678; host ports are listed in [components.json](components.json).
Release uses the ordinary Python entry point without debugpy. A Release service
continues running when its live Release log console is stopped.

For the UV root/cluster APIs and JWT generator, Release uses Gunicorn as in their
repository Dockerfiles; Debug uses the single-process Python entry point. The
selected target is kept out of the peer-release preparation during Debug, so a
startup bug in its edited code can be reached under the debugger.

The original installed containers are retained, stopped with restart disabled, as
`<name>.before-oak-source`. Normal execution now uses the source Release containers.
During Debug only, that source Release container is temporarily retained as
`<name>.before-oak-debug`. Shift+F5 restores it, rather than returning to the old lab build.

Inherited environment values, logs and recovery state are private, mode 0600 under
`/root/.cache/oakestra-debug/oakestra-net-load-balancing-project/`. They are outside Git. Never use
`--remove-orphans`: the private Compose files intentionally manage one component each.
The supplied helper targets this lab's bridge networks and rejects host networking.

If VS Code disconnects, terminate the debugging session and recover on that host:

```bash
cd /opt/oakestra-dev/oakestra-net-load-balancing-project
python3 debug-guide/scripts/manager.py status root_service_manager
python3 debug-guide/scripts/manager.py restore root_service_manager
```

Substitute the selected component. The cluster network manager's current source
clears its jobs cache at startup; the helper snapshots a running manager's cache and
reseeds it after startup/restore. Avoid concurrent application deployment while testing
that manager. Debugging/releasing the JWT generator creates new keys; the helper
refreshes the running root API managers so they fetch the new public key. Old JWTs
need a fresh login after key rotation.

## Go services and workers

Go Debug builds use `-gcflags="all=-N -l"`; Release builds use normal optimization.
The root/cluster schedulers use a containerized Delve DAP server, loopback publishing
and a mounted source tree at its actual server path. Worker Delve runs directly as
root on the Linux host. Worker binaries are built by [build-worker.sh](scripts/build-worker.sh).

Worker Release binaries live in ignored `debug-guide/.runtime/release/`. A targeted
`90-oakestra-source.conf` systemd drop-in selects them; installed `/usr/bin` binaries
are retained. Debug binaries are separate files, so compiling a debug build does not
replace a running release executable. NodeEngine's daemon is `internal/daemon`, not
the top-level management CLI.

The source Release also builds the current NodeEngine management CLI. Source CLI
wrappers in `/usr/local/bin` select the current `NodeEngine`/`NetManager` binaries;
the older `/usr/bin` copies are retained. This keeps configuration commands on the
same JSON schema as the running source daemon.

The core worker helper also migrates the four known legacy `virutalizaiton_*` JSON
keys to the current `virtualization_*` spelling. It preserves their values, rejects
conflicts and privately backs up the original config before an atomic write. The
IP/cluster settings and SSH configuration are not changed by this migration.

[worker.py](scripts/worker.py) coordinates the selected worker daemon. NetManager Debug
temporarily substitutes an idle systemd command so NodeEngine cannot launch a second
NetManager. After the debug registration socket appears, NodeEngine starts normally.
Stop removes this runtime override and restores the source Release pair.

After an interrupted worker debug session, end its Delve/debugged process before:

```bash
python3 debug-guide/scripts/worker.py restore
systemctl is-active nodeengine netmanager
```

## Editor support and command-line use

[setup-editor.sh](scripts/setup-editor.sh) installs gopls, creates an ignored Go module
workspace, and prepares isolated Python 3.10 editor environments on controller hosts.
Core's main editor interpreter is `.venv/bin/python`, managed with frozen UV.
Legacy subprojects have their own `.venv`; select it with **Python: Select Interpreter**
when editing those components. The network project's combined editor environment is
`debug-guide/.runtime/editor-venv`. These environments are for completion/tests;
service runtime dependencies remain in the containers. Never install legacy pip
requirements into the core UV workspace environment.

To repeat preparation on another configured host:

```bash
bash debug-guide/scripts/setup-editor.sh
```

To run the same multi-server release task from a remote terminal:

```bash
read -rsp 'Lab root password: ' SSHPASS
printf '\n'
export SSHPASS
python3 debug-guide/scripts/lab-run.py release root_service_manager
unset SSHPASS
```

Use `plan root_service_manager` to display the selected host and phases without deploying.
Use `debug root_service_manager` only when you will attach a debugger afterward; F5 does both steps.
Do not run the old installation scripts or global Docker cleanup commands as a debug task.

References: [VS Code Remote SSH](https://code.visualstudio.com/docs/remote/ssh),
[Go debugging](https://github.com/golang/vscode-go/blob/master/docs/debugging.md),
[debugpy command line](https://github.com/microsoft/debugpy/wiki/Command-Line-Reference).
