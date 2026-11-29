# Project-only VS Code launchers

## Start coding

Double-click [Start-Development.cmd](../Start-Development.cmd) in this repository's
root. Choose a server, enter its password and let VS Code open the remote project.
Save your changes, set a breakpoint and press **F5**. Select **Release (no breakpoints)**
for ordinary execution. Stop Debug with **Shift+F5** to restore source Release.

The launcher uses a dedicated Oakestra editor environment shared only by these two
project launchers. Its settings, SSH configuration and extension directory live in:

```text
%LOCALAPPDATA%\Oakestra\VSCode\
  UserData\User\settings.json
  Extensions\
  SSH\config
  SSH\known_hosts
  setup.json
```

VS Code is launched with explicit `--user-data-dir` and `--extensions-dir` paths.
Your normal VS Code user settings, extensions directory and unrelated projects
are not modified by Setup or Start. Python/Go/debugger settings are also kept in
the generated remote project workspace. A normal VS Code profile alone would not
isolate application-scoped Remote SSH settings, so a separate user-data directory
is used here.

## One-time setup and daily use

The laptop is already prepared. On a new laptop, the first launch automatically
runs [Setup-VSCode.ps1](Setup-VSCode.ps1) once. It reuses installed extension files
when available and installs only missing extensions into the isolated directory.
It writes the project SSH config and verified public host keys there. SSH remains
password-based; no password is stored and no login key is installed.

After setup, **Start reads the saved setup record and skips setup/installation**.
It only checks the selected server, generates its workspace and opens VS Code.
It does not invoke apt, pip, UV, Go tool installation or a platform installer.
The server tools/editor environments prepared for this lab are reused.

For this lab, VS Code Server 1.148.0 (commit
`661626d0e72f97806550790a98fb87116c9db825`) and the Linux Go/Python/debugger
extensions are already preloaded and verified on all eight hosts. They remain
cached on each host. Later connections reuse them; a VS Code
version change may require its matching server version once. Extension automatic
updates are off in the isolated environment; update deliberately when required.

Server downloads are configured to happen on the laptop and transfer over SSH
(`remote.SSH.localServerDownload: always`), avoiding a stalled direct download
from the lab host. This setting exists only in the isolated Oakestra editor.

F5 builds/deploys application source using the existing toolchains and Docker
cache. Recompiling your edited source is expected. Python image dependencies use
cached Docker layers; changing requirements or clearing caches can require a new
dependency build. Routine runs do not reinstall the server tools.

To repair only the isolated laptop environment explicitly:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\debug-guide\Setup-VSCode.ps1
```

Or pass `-RepairSetup` to the normal launcher. Changes to Setup itself invalidate
its saved setup hash, so a new setup version is applied once. Nothing is written
to the normal `%APPDATA%\Code\User\settings.json` or `~/.ssh/config` by these scripts.
Changed isolated settings/config files have private backups under
`%LOCALAPPDATA%\Oakestra\EditorBackups\`.

## Direct launch options

Run from this repository on the laptop:

```powershell
# Interactive server selection.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1

# Root Debug, cluster A Debug, or worker B1 Debug.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-cluster-a
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-worker-b1

# Select ordinary Release as the first profile.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -Mode Release

# Select a particular component owned by this project and host role.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -Component root_service_manager

# Preflight without opening another VS Code window.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -NoOpen

# Open the Load Generator's editing/tmux workspace.
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-loadgen
```

Other aliases are listed in [the host guide](01-laptop-and-hosts.md); components
are listed in [the workflow](02-debug-workflow.md). [Connect.ps1](Connect.ps1)
forwards the same options. SSH preflight, VS Code login and the F5 peer-deployment
task can each prompt for the password. These are authentication prompts, not setup.

## Generated workspace

[prepare-workspace.py](scripts/prepare-workspace.py) creates an ignored file such as:

```text
/opt/oakestra-dev/oakestra-net-load-balancing-project/debug-guide/.runtime/workspaces/Debug-root_service_manager.code-workspace
```

Only components belonging to that host role appear. The chosen component/mode is
first on initial open. VS Code remembers a later profile choice; check its name
before F5. Opening the workspace does not automatically run a service. Source
changes are not copied between hosts; use Git for shared changes.

On the Load Generator, **Ctrl+Shift+B** starts the default tmux documentation-endpoint
smoke load; **Terminal > Run Task** offers status/attach/stop. Custom application
traffic is described in [the load guide](03-load-generator.md).

References: [VS Code isolated CLI environments](https://code.visualstudio.com/docs/configure/command-line#advanced-cli-options),
[Remote SSH](https://code.visualstudio.com/docs/remote/ssh).

## If a connection stops at “Downloading with wget”

`Installing to /root/.vscode-server` is the initial VS Code Server bootstrap.
The wget/BusyBox capability messages are informational. An empty archive with
no active installer means that download did not complete. The configured local
download path lets the laptop fetch the matching version and transfer it through
SSH instead of waiting for the server's outbound internet access.

Open the project with `Start-Development.cmd` so it uses the isolated settings.
Enter the SSH password in that window. Do not delete the existing server cache
or reinstall Go, Python, Delve or Oakestra to fix a failed VS Code download.
VS Code Server and its remote extensions are reused after the first successful
connection. Microsoft lists the download endpoints and local-transfer behavior
in [the Remote Development FAQ](https://code.visualstudio.com/docs/remote/faq#what-are-the-connectivity-requirements-for-vs-code-server).
