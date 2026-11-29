# Oakestra net: remote development

The code lives on your Linux servers. VS Code on the laptop edits it through
**Remote SSH with the root password**. Both Debug and Release execute on the servers.

## Start here

From this repository on the laptop:

```powershell
powershell -ExecutionPolicy Bypass -File .\debug-guide\Connect.ps1 -HostAlias oak-root
```

Choose `oak-cluster-a`, `oak-cluster-b` or a worker alias when editing that host.
Enter the SSH password and open the supplied workspace. Then:

1. Save your changes in the **remote** checkout.
2. In **Run and Debug**, select the component on that host.
3. Choose its **F5 redeploy + debug/attach/launch** profile, set a breakpoint and press F5.
   Enter the lab root password when prompted. The task prepares peer components in
   source Release mode, rebuilds the selected target and attaches its debugger.
4. For ordinary execution choose **Release (no breakpoints)** and press F5.
   It redeploys the selected source and leaves the service running after the launch task exits.
5. Stop a debugging session with Shift+F5. Its source Release version is restored.

Stopping restores Release mode; it does not undo source edits.

Use the **Release profile** for a run without breakpoints; an attach profile is
not a release launcher. Use Stop then F5 after editing, so the deployment task runs again.

- [Laptop, aliases and Git](01-laptop-and-hosts.md)
- [Profiles, source deployment and recovery](02-debug-workflow.md)
- [tmux traffic generation](03-load-generator.md)
- [Verified checks](04-verification.md)
- [Clean baseline and backups](05-reset-and-backups.md)
- [Workspace](oakestra-net.code-workspace)

No SSH passwords, private keys, runtime environment snapshots, database backups or
build outputs are committed. This guide prepares development; it does not implement
HALO. The algorithm's implementation plan remains in [this project's guide](../load-balancing-docs/readme.md).
