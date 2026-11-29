# Stepping, variables and live logs

## Debug normally

Open the remote project with [the Windows launcher](../Start-Development.ps1).
Choose the matching component in Run and Debug, set a breakpoint in executable
source, save, and press **F5**. The task rebuilds/deploys that component and prepares
its peers in Release. A breakpoint pauses the actual process on the selected server.

| Key / view | Purpose |
|---|---|
| F10 — Step Over | Execute the current statement, then pause at the next statement. |
| F11 — Step Into | Enter the called function when its source is debuggable. |
| Shift+F11 — Step Out | Finish the current function and pause in its caller. |
| F5 — Continue | Resume until another breakpoint or stop. |
| Shift+F5 — Stop | End Debug, stop its log watcher and restore source Release. |
| Variables / Watch / Call Stack | Inspect values, expressions, frames and callers while paused. |

Python profiles use `justMyCode: true`, so third-party library frames are normally
skipped. The project source and shared in-repository libraries remain debuggable.
Go Debug builds disable optimization/inlining with `-gcflags="all=-N -l"`;
Release uses ordinary optimized builds.

On a worker, **NetManager CLI status (worker; no daemon restart)** debugs the management
CLI separately from the daemon. Its default argument is `status`; its build task
does not restart either worker daemon. The Go test profile also runs without a
service restart. Choose the daemon's normal profile for long-running service logic.

## Where output appears

| Execution | Output location |
|---|---|
| Python Debug stdout/stderr, including `print()` | **DEBUG CONSOLE**, using `redirectOutput: true`. |
| Go Debug stdout/stderr, including Go logger output | **DEBUG CONSOLE**, using `outputMode: remote`. |
| Container stdout/stderr and configured Python log files | The component's **TERMINAL** task, with component/source prefixes. |
| Worker Release service output | The Release **TERMINAL**, following systemd and the installed append-only log file. |
| CLI and Go test profiles | **DEBUG CONSOLE**. |

Use **Ctrl+Shift+Y** for Debug Console, or open **Terminal** in the bottom panel.
During Debug, its task is named `OAK: lab debug <component>`. The build output and
live service logs share that task terminal. Python messages can appear both in
Debug Console and in the container log stream. File-only messages appear in the
terminal. Program logging levels still apply: the viewer cannot show a message
the application's configured logger suppresses.

The [console helper](scripts/console.py) waits for file readers before signalling
task readiness, follows rotating log files and reattaches after container restarts.
For these Python APIs the configured files are `/tmp/sm.log` or `/tmp/cm.log`.
Worker Release units append to `/var/log/oakestra/nodeengine.log` or
`/var/log/oakestra/netmanager.log`. No application logging configuration is changed.

## Release with a live console

Choose **Release (no breakpoints)** and press F5. After deployment the launcher
keeps the terminal open to follow logs. Stopping this Release console stops only
the watcher; the selected service continues running. A later F5 redeploys the
edited source. Stop the current console/session before starting another for the
same component. No debugger packages are installed during a normal launch.

To reopen a log viewer manually in the remote project terminal:

```bash
python3 debug-guide/scripts/console.py follow root_service_manager
```

Press Ctrl+C to stop watching. After an interrupted **Debug** session, terminate
its debugging process/adapter and use the owning project's recovery command:

```bash
python3 debug-guide/scripts/console.py restore root_service_manager
```

On a worker, substitute `NetManager`. This stops the owned log watcher and invokes
the existing component-specific restore helper. No general Docker cleanup or
platform reinstallation is needed.

## Repeating verification

The results are recorded in [the verification record](04-verification.md).
Run checks on the component's matching host, with no other debugger owning it:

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

`--stepping` temporarily inserts a small check into the real service entry point,
rebuilds/runs that service under its actual debugger, enters a function, steps over
a statement, steps out, checks a watched value changing from 10 to 11, and verifies
stdout/stderr DAP events. It also checks the original startup/HTTP breakpoint where
applicable. Source bytes are restored afterward, with a private recovery backup
under `/root/.cache/oakestra-debug/<repository>/step-check-backups/`.
Avoid editing the same entry point while that check runs.

The log check writes clearly tagged test lines to the existing service output/file
streams and checks receipt in the viewer; it does not restart the service.
[check-workflow.py](scripts/check-workflow.py) additionally exercises the multi-host
prelaunch, background-task readiness, real debugger, post-Debug restore and Release
console lifecycle. It needs the lab password in the existing in-memory `SSHPASS`
environment variable, as described in [the workflow](02-debug-workflow.md).

References: [Python output redirection](https://code.visualstudio.com/docs/python/debugging#_redirectoutput),
[Go DAP output and debugging](https://github.com/golang/vscode-go/blob/master/docs/debugging.md).
