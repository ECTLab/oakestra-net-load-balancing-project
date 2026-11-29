# Verification record

Verified on **2026-11-29** on the supplied eight-host lab. The structured results
for this project are in [verification-results.json](verification-results.json).
Application algorithm source was restored after every temporary source-edit check.

## This project's coverage

| Location | Backend component | Instances |
|---|---|---:|
| Root | root service manager | 1 |
| Two clusters | cluster service manager on each | 2 |
| Four workers | NetManager daemon on each | 4 |

| Check group | Successful checks |
|---|---:|
| Actual backend process instances | 7 |
| Management CLI on each of four workers | 4 |
| Existing Go test-package debug profile on worker A1 | 1 |
| Total source-edit / stepping / watch / output checks | **12** |
| Release stdout/stderr/file-log transport checks | **7** |

Together, the two project reports cover **28 backend instances, 8 CLI executions
and 2 Go test-package profiles**, all using actual debugpy/Delve DAP servers.

Every stepping check edited the real entry point temporarily, built/ran that
component, hit a breakpoint, entered the called function, stepped over a statement,
stepped out to the caller and inspected a watched value changing from **10 to 11**.
Both stdout and stderr were received as Debug Console output events. Original
startup/HTTP breakpoints were also checked where applicable; monitors continued
running. CLI/test checks exited with code 0 without restarting worker daemons.
Recorded line numbers refer to the temporary instrumented layout. The original
source bytes and temporary Go helper files were restored/removed afterward.

## Live log checks

The viewer received tagged stdout/stderr lines from the running Release processes
and tagged lines from every configured Python log file. Viewer shutdown was clean
and did not restart the service. The checks exposed a rotation/startup race in
cluster-manager file logs; the reader now opens before task readiness and retains
file handles across rotation. The corrected path passed on both clusters.

Python Debug uses `redirectOutput: true`; Go uses `outputMode: remote`. File,
container and systemd output is followed in the selected component's task terminal.
See [stepping and live logs](07-stepping-and-logs.md).

## F5 and Release lifecycle

Full multi-host prelaunch, background-task readiness, debugger breakpoint/variables,
post-Debug restoration and the live Release console passed for **cluster A `cluster_service_manager` and worker A1 `NetManager`**.
These representative flows cover the Python and Go container/worker launch paths
across the two projects. Stopping the Release viewer left the same service process
running.

An immediate Debug-to-Release check found an unnecessary debug-port bind in the
Release path. Release now skips that bind; Debug permits socket reuse after the
previous session. The corrected Debug/Release cycles passed.

At completion, all 28 backend instances were running source Release, with no active
debugger state or public debug port. The 58 generated role-specific workspaces on
all eight hosts were refreshed and their task references, output settings and
Debug/Release selections checked.

## Editor and connection checks

- VS Code Server **1.148.0**, commit `661626d0e72f97806550790a98fb87116c9db825`,
  was preloaded on all eight hosts, matching the laptop client.
- Linux Go, Python, Python Debugger, Pylance and Python Environments extensions
  were installed and listed successfully. Each host's real terminal PTY and local
  editor-server HTTP endpoint passed; temporary test listeners were stopped.
- Laptop setup/launch uses isolated user-data, SSH and extension paths. Normal
  VS Code settings remain unchanged; repeated daily launch skips installation.
- Password SSH remains enabled. No new login key is installed or password saved.
- Windows PowerShell syntax, Python syntax, Bash syntax/LF endings, JSON/workspace
  parsing, task references, Markdown file links and tracked credential scans passed.

The checks exercise the real debugger and editor-server protocols. The desktop's
password/workspace-trust prompts remain normal interactive steps; this record does
not claim that GUI buttons were clicked automatically.

## Repeat a check

On the matching controller host, with no other session owning the component:

```bash
python3 debug-guide/scripts/check-manager.py root_service_manager --stepping
python3 debug-guide/scripts/check-console.py root_service_manager
```

On a worker:

```bash
python3 debug-guide/scripts/check-go.py NetManager --stepping
python3 debug-guide/scripts/check-utilities.py cli
python3 debug-guide/scripts/check-utilities.py tests
```

The default helpers restore their component in a `finally` block. The workflow
checker owns restoration when it explicitly requests `--external-restore`.
Use normal F5 profiles for day-to-day development.

## Previously verified baseline

Both clusters and all four Docker-capable workers registered. Root login and an
authenticated empty applications list returned HTTP 200 after the authorized reset.
The tmux smoke run completed 10/10 requests at 2 RPS for 5 seconds, with zero failed
or skipped arrivals. All six MongoDB backup archives were restored in isolated
temporary containers and collection counts matched; laptop backup copies passed
SHA-256 checks. See [backups](05-reset-and-backups.md).

These checks validate source deployment, debugging and log transport. Application
SLA placement, virtual-Service-IP distribution and HALO performance are separate
experiments. No HALO algorithm implementation was changed by this setup.
