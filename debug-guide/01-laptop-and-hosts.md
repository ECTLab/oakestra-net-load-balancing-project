# Laptop and server setup

## Installed on this Windows laptop

VS Code, OpenSSH client, Remote SSH, Go, Python and Python Debugger extensions.
Remote SSH default extensions include Go, Python and Python Debugger, so VS Code
installs them in the remote extension host when you first connect. If VS Code asks
for the server platform, select **Linux**. Trust only your own checkout when prompted.

SSH aliases are defined in `C:\Users\USER\.ssh\oakestra-hosts.conf`, included
by the SSH config selected in VS Code (normally `C:\Users\USER\.ssh\config`). The [example](ssh-hosts.conf.example) documents
the same configuration. Each connection prompts for the root password; no SSH
key is required. Keep host-key verification enabled. A changed key needs checking
before replacing its saved entry.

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

Alternatively, use **Remote-SSH: Connect to Host**, select an alias, enter the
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

Useful connection check: `ssh oak-cluster-a hostname` in a laptop terminal.
The initial VS Code Server/remote extension installation requires outbound access
to Microsoft's download services; that first connection may take a few minutes.

The main workspace uses the prepared editor environments described in [the workflow](02-debug-workflow.md#editor-support-and-command-line-use). Remote extensions run on the selected Linux host; local extension installation alone is insufficient.
