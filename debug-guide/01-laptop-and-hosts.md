# Laptop and server setup

## Dedicated editor environment

VS Code and Windows OpenSSH are reused. The Oakestra launchers use an isolated
editor settings/extension directory under `%LOCALAPPDATA%\Oakestra\VSCode\`.
Normal VS Code user settings and other projects are unchanged. Missing extensions
are prepared once; subsequent launches skip setup. Remote extensions and server
toolchains are retained between sessions. See [setup and caching](06-launchers.md).

The isolated SSH config is `%LOCALAPPDATA%\Oakestra\VSCode\SSH\config`.
It contains these lab aliases and password-only root authentication. Its separate
`known_hosts` file contains the verified public server keys. A conflicting key
stops setup until the fingerprint is checked. No SSH password is saved.

| Alias | Address | Role |
|---|---|---|
| oak-root | 172.16.10.254 | Root orchestrator |
| oak-cluster-a | 172.16.10.250 | Cluster A controller |
| oak-cluster-b | 172.16.10.249 | Cluster B controller |
| oak-worker-a1 | 172.16.10.252 | Cluster A worker 1 |
| oak-worker-a2 | 172.16.10.251 | Cluster A worker 2 |
| oak-worker-b1 | 172.16.10.248 | Cluster B worker 1 |
| oak-worker-b2 | 172.16.10.247 | Cluster B worker 2 |
| oak-loadgen | 172.16.10.246 | Load generator |

## Open a remote workspace

Double-click [Start-Development.cmd](../Start-Development.cmd) in this project's
root, or run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-cluster-a
```

The launcher configures the laptop and opens a role-specific workspace. See
[launcher options](06-launchers.md). It creates workspaces on the server under
`debug-guide/.runtime/workspaces/`; those generated files stay outside Git.

Inside the isolated Oakestra VS Code window, you can also use
**Remote-SSH: Connect to Host**, select an alias, enter the
password and choose **File > Open Workspace from File**:

```text
/opt/oakestra-dev/oakestra-net-load-balancing-project/debug-guide/oakestra-net.code-workspace
```

The bottom-left corner must show the intended SSH host. A file opened from `D:\`
is a laptop file; it does not update the server. Open another VS Code window to
debug a second host. Source edits and breakpoints then belong to that host.

## Git while editing remotely

The new checkouts use your fork's `lb_develop` branch and retain `origin`.
Use a separate development branch for algorithm changes:

```bash
git switch -c halo/my-change
git status --short
git diff
```

Set your own Git author before committing. A server's root password does **not**
authenticate GitHub. Push from the laptop after fetching your changes, or configure
your own GitHub authentication on the server; do not embed a PAT in an origin URL.
Do not run `git reset --hard` or copy a laptop checkout over edited remote files.

Connection check from a laptop PowerShell terminal:

```powershell
ssh -F "$env:LOCALAPPDATA\Oakestra\VSCode\SSH\config" oak-cluster-a hostname
```
The matching VS Code Server 1.148.0 and Linux editor extensions were preloaded on
all eight hosts and checked locally, including the terminal PTY. Normal reconnects
reuse that cache. A future VS Code version may need its matching server once.

The main workspace uses the prepared editor environments described in [the workflow](02-debug-workflow.md#editor-support-and-command-line-use). Remote extensions run on the selected Linux host; local extension installation alone is insufficient.
