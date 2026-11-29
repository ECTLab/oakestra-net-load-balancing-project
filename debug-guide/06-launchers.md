# Windows launchers and automatic VS Code setup

## Normal start

Run **[Start-Development.cmd](../Start-Development.cmd)** from this repository's
root folder. It invokes [Start-Development.ps1](../Start-Development.ps1) using
Windows PowerShell with an execution-policy override for that process only.
It does not change the machine's PowerShell execution policy.

The launcher shows the eight lab servers. Choose the server containing the code
you want to edit. Press Enter for the root. It then:

1. Checks VS Code/OpenSSH, installs missing editor extensions and merges laptop settings.
2. Configures the lab SSH aliases and already-verified public host keys.
3. Uses password SSH to check the selected server and create its ignored workspace.
4. Opens that workspace through VS Code Remote SSH.

The preparation step does not rebuild, restart or reset Oakestra. **F5** performs
deployment. Initial SSH preparation, VS Code login and the F5 multi-host task can
each ask for the password. No password is stored or placed on the command line.
The first Remote SSH connection installs the configured remote editor extensions.

## PowerShell options

Run these commands from this project's root on the laptop:

```powershell
# Choose a host interactively.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1

# Open the root, ready for Debug.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root

# Edit cluster A.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-cluster-a

# Edit the first worker in cluster B.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-worker-b1

# Open with the selected component's ordinary Release profile first.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -Mode Release

# Choose a specific component owned by this project and host role.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -Component root_service_manager

# Check/prepare a server workspace without opening another VS Code window.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -NoOpen

# Open the Load Generator; use its tmux tasks rather than F5.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-loadgen
```

Use `oak-cluster-b`, `oak-worker-a1`, `oak-worker-a2` or `oak-worker-b2` similarly.
All component names and source entry points are in [the workflow](02-debug-workflow.md).
[Connect.ps1](Connect.ps1) remains a compatible entry point and accepts the same
host/mode/component options.

## Workspace selection

[prepare-workspace.py](scripts/prepare-workspace.py) reads this project's canonical
workspace and component manifests. It writes a generated workspace on the selected
server under:

```text
/opt/oakestra-dev/oakestra-net-load-balancing-project/debug-guide/.runtime/workspaces/Debug-root_service_manager.code-workspace
```

The filename changes with the selected component and Debug/Release mode. The
workspace's source folder points at this project's actual remote checkout. Only
profiles belonging to that host role appear; the selected component/mode comes
first on initial open. Other components of the same role remain selectable.
The normal F5 peer preparation and post-Debug Release restoration are retained.
Opening a workspace does not automatically run its first profile.

Interpreter paths, Go tools/module workspace, terminal working directory and window
title are configured. Legacy core Python components use their existing isolated
editor environments when selected. Missing server tools/editor environments cause
a clear preflight error rather than opening an unusable workspace; recovery is in
[the workflow](02-debug-workflow.md#editor-support-and-command-line-use).

The Load Generator workspace has **tmux load start/status/attach/stop** tasks.
**Ctrl+Shift+B** starts the default 60-second, 5-RPS documentation-endpoint smoke
run. Use **Terminal > Run Task** for the other actions, or use the customizable
commands in [the load guide](03-load-generator.md). This default is not an
application load-balancing benchmark.

## What Setup changes

[Setup-VSCode.ps1](Setup-VSCode.ps1) is run automatically by the launcher. To repeat
only laptop configuration:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\debug-guide\Setup-VSCode.ps1
```

It installs missing Remote SSH, Go, Python, Python Debugger and Pylance extensions;
sets the lab hosts' remote platform to Linux; enables the login terminal; and
configures those language extensions for automatic remote installation. Existing
unrelated settings values and SSH host entries are retained. Settings JSONC
comments/trailing commas are accepted; settings are rewritten as ordinary JSON.
Changed editor/SSH files are backed up outside Git under:

```text
%LOCALAPPDATA%\Oakestra\EditorBackups\
```

The generated `~/.ssh/oakestra-hosts.conf` is included first in the SSH config.
Aliases use root and password authentication, with public-key login disabled.
Pinned public host keys are merged into `known_hosts`; a conflicting saved key
stops setup. An existing VS Code `remote.SSH.configFile` setting is honored.
No SSH daemon settings, passwords or application data are changed. Running Setup
again with the same settings leaves those files unchanged.

## References

- [VS Code Remote SSH and default remote extensions](https://code.visualstudio.com/docs/remote/ssh)
- [VS Code command-line options](https://code.visualstudio.com/docs/configure/command-line)
