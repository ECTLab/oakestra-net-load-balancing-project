# Oakestra network: remote development

The code lives on the Linux servers. VS Code on the laptop edits it through
**Remote SSH with the root password**. Debug and Release both run on those servers.

## Start coding

Double-click **[Start-Development.cmd](../Start-Development.cmd)** in this project's
root folder. Choose a server, enter its SSH password and let VS Code connect.
The launcher opens an Oakestra-only VS Code environment and a workspace for that
server's role. Your normal VS Code settings are unchanged. Setup runs once; later
launches reuse the installed tools and cached environment.
You do not need to edit VS Code or SSH configuration files.

For a direct PowerShell launch from this repository:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root
```

1. Enter the password in VS Code when prompted; trust your own remote checkout.
2. Edit and save the **remote** source files.
3. Set a breakpoint and press **F5**. The first profile on a new workspace is the
   selected component's Debug profile. Other components run in source Release.
4. For ordinary execution, select **Release (no breakpoints)** in Run and Debug.
   F5 rebuilds/redeploys the selected source and leaves it running.
   The live Release console can be stopped while the service keeps running.
5. **Shift+F5** stops Debug and restores source Release. It keeps your source edits.

Debug prints appear in **DEBUG CONSOLE**; file/service logs also appear in the
component's **TERMINAL**. Use **F10**, **F11** and **Shift+F11** for stepping.

To open with Release as the first profile instead:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-root -Mode Release
```

VS Code remembers a profile you choose later. Check its name before F5. Stop then
F5 after editing so deployment runs again. Source changes are not copied between
servers; use Git when applying a shared change to other server checkouts.

- [Launcher options and automatic configuration](06-launchers.md)
- [Laptop, aliases and Git](01-laptop-and-hosts.md)
- [Profiles, source deployment and recovery](02-debug-workflow.md)
- [Stepping, variables and live logs](07-stepping-and-logs.md)
- [tmux traffic generation](03-load-generator.md)
- [Verified checks](04-verification.md)
- [Clean baseline and backups](05-reset-and-backups.md)

No passwords, private keys, runtime snapshots, backups or build outputs are
committed. This prepares development; HALO implementation guidance remains in
[this project's algorithm guide](../load-balancing-docs/readme.md).
