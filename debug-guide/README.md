# Oakestra network: complete remote development manual

This is the single English manual for this project's development environment. Run every Windows command below from this repository's root. Application source stays on Linux; the laptop provides VS Code, a password store and the launcher. Debug, Release and Tsung run on the selected Linux hosts.

This repository owns the network service managers and worker NetManager. Core orchestrators, placement schedulers and NodeEngine belong to the separate core repository.

## 1. Prepare the laptop and private inventory

Install Visual Studio Code and the Windows OpenSSH Client once. Git is needed for your normal source-control workflow. Use **Windows PowerShell 5.1 (`powershell.exe`)**, and open it in this checkout:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
$dev = ".\debug-guide\Develop.ps1"
& $dev -Action Configure -Edit
```

This creates or opens the private inventory at `%LOCALAPPDATA%\Oakestra\Lab\inventory.json`. Fill the placeholders using your own deployment. The checked-in [example](config/inventory.example.json) contains no real server addresses or credentials. Each server entry has:

| Field | Meaning |
|---|---|
| `alias` | A unique short name used in commands and the server menu. |
| `ip` | The actual IP address or DNS name, entered only in the private inventory. |
| `hostname` | The exact output of `hostname` on that Linux server. |
| `role` | `root`, `cluster`, `worker` or `loadgen`. |
| `cluster` | Optional documentation of a worker's cluster; it does not reconfigure Oakestra. |

Keep one root and add as many clusters, workers and load generators as needed. The two `repositories` entries describe the core and network checkouts, including their HTTPS URL, branch and directory. `remoteRoot` is their common Linux parent directory.

Verified SSH public host keys belong in `known_hosts` beside the private inventory. For an added host, run:

```powershell
& $dev -Action TrustHost
```

Select that host, compare the displayed fingerprints with its console, and accept only the matching keys. Existing verified keys are retained. Then prepare the isolated laptop environment:

```powershell
& $dev -Action Prepare
```

Only missing project extensions are installed. VS Code settings, SSH configuration and extension files live under `%LOCALAPPDATA%\Oakestra\VSCode`; ordinary VS Code settings and unrelated projects are unaffected. Repeated launches use the cached setup. Matching Linux VS Code Server versions and extensions are reused; upgrading the laptop editor can require its matching remote server once.

## 2. Prepare Linux hosts once

For this existing lab the hosts are already prepared. Power on the configured root, cluster controllers and workers before a full F5 run; the load generator is needed only for traffic. The laptop must reach their SSH endpoints through the lab network or VPN. Do not reinstall Oakestra for daily coding. A new controller or worker must first have a normal, working Oakestra deployment for its role; the development helpers reuse those containers, service configurations and runtime images. All managed SSH sessions use `root` and password authentication.

For a new development host, add it to the private inventory and trust its key, then run:

```powershell
& $dev -Action Provision
```

Select the new host. Provision sends the private inventory and known keys outside Git, installs missing development tools, clones missing core/network checkouts, prepares source Release and the editor environments. Existing Git checkouts are never pulled, reset or replaced. It does not wipe applications or databases. Keep existing checkouts' guide files current before provisioning; automatic replacement of someone else's source is intentionally avoided.

A new load generator needs Linux with `apt-get`; Provision installs missing Tsung/tmux once. It uses system Python and does not need the backend Go toolchain. Network access is needed for missing packages or a first clone, not for ordinary cached launches.

## 3. Save and reuse each host's password

Open a workspace:

```powershell
& $dev
```

Choose a server. The first use asks for its password in PowerShell and saves it encrypted with Windows DPAPI for the current Windows user. Missing peer passwords are also collected in PowerShell once, because F5 prepares the other backend layers.

Later launches show:

```text
Use saved root password for <alias> [<address>]? [Y/n]:
```

Press **Enter** for Yes. Answer **N** to enter and replace that host's password. Passwords are separate for each address and never stored in a Markdown file, workspace, command-line argument or Linux configuration file. The local UI extension supplies them to the F5 deployment task in memory. No SSH login key is installed and the servers' authentication method is unchanged.

Remote SSH and F5 do not ask for the same saved passwords again. Workspace Trust or a newly changed SSH host key is a separate editor/host-verification decision. The launcher reuses the Oakestra window by default. Add `-NewWindow` to keep another host/component open in a separate Oakestra window. Authentication does not create extra windows, and unrelated VS Code windows are left open.

Running the launcher with no arguments starts a guided menu: **Action → Server → Component → Debug/Release**. Enter a listed number or name; press **Enter** to accept the displayed `[default]`. Invalid menu input is retried. The component list comes from this repository's manifests and is filtered by the selected host's role, so adding inventory hosts does not require editing the launcher. **Ctrl+C** cancels.

Concurrent launchers take turns updating the shared Oakestra editor profile
on the laptop. They can open independent remote workspaces after setup.
Regenerating a workspace leaves its previous complete file available until the
new file is ready. Unchanged workspace files are reused.

| Setting | Default and selection |
|---|---|
| Action | `Open`; the menu also offers checks, load operations, laptop setup, host provisioning, inventory editing and host-key review. |
| Server | First compatible entry in the private inventory; select its number or alias. |
| Component | The ordinary component for the role, marked `[default]`; all other components owned by this project and role are listed. |
| Mode | `Debug`; select `Release` for execution without breakpoints. A load-generator workspace is an editor/tmux workspace. |
| Load source | `NewGET`, or choose `ExistingXML` and a recent private file / enter its path. |
| Generated workload | `ArrivalRate=5`, `DurationSeconds=60`, `MaxUsers=1000`; omitted values are editable in the guided load flow. |
| Target URL | Required when generating a workload; no endpoint is guessed. |
| XML output / Run ID | Unique private XML path / unique run name; Enter keeps the generated value. Existing output files are protected; overwrite defaults to No. |
| `InventoryPath` | `%LOCALAPPDATA%\Oakestra\Lab\inventory.json`; use `Configure` to edit the private inventory, or supply a different private path. |
| `NoOpen` | Off; the guided Open flow asks whether to open VS Code, default Yes. `Check` never opens it. |
| `NewWindow` | Off; reuse the editor window. Add this switch for separate concurrent host/component windows. |
| `ForceSetup` | Off; the guided refresh question defaults to No and reuses the cached editor. |
| `Edit` | Off for an explicit Configure command; the guided Configure flow offers Notepad with default Yes. |
| Saved password / new host key | Reuse password: Yes. Trust a newly reviewed host key: No. |

Valid explicit arguments skip their selection questions. Use `-Interactive` to ask for other omitted settings, for example `& $dev -Action Check -Interactive`. For automation, `-NonInteractive` uses defaults and saved passwords without prompts; invalid input, a missing required URL/file or an unavailable saved password fails with a message. It never trusts a new SSH host key. Do not combine the two switches. PowerShell also checks the declared action/mode choices and numeric bounds before running the script.

Component/host typos, invalid numbers, URL errors and malformed/incompatible XML are handled before SSH. Missing configuration, file-access failures and connection errors produce a short message; add `-Verbose` for the script location. A failed remote command is not automatically retried: check its state before repeating a deployment or load run. `LoadNew` only creates a local private XML file and does not require a server connection.

## 4. Choose this project's component

| Host role | Components owned by this repository |
|---|---|
| Root | `root_service_manager` |
| Cluster | `cluster_service_manager` |
| Worker | `NetManager` |

Choose the component from the role-filtered menu; Enter selects the marked default. To select a component explicitly:

```powershell
$clusterAlias = Read-Host 'Cluster alias from the private inventory'
& $dev -HostAlias $clusterAlias -Component cluster_service_manager -Mode Debug
```

For an invalid component or host-role mismatch, the launcher offers the valid choices again; `-NonInteractive` fails with that list before SSH. The lower-left VS Code indicator must show the intended remote alias. Open files under the remote checkout, not a laptop `D:` path or the older installed source tree. The generated workspace is under `debug-guide/.runtime/workspaces` on that host.

## 5. Debug, deploy and inspect output

1. Edit the remote source and save it.
2. Select this component's **Debug** profile in Run and Debug.
3. Set a breakpoint on an executable statement and press **F5**.
4. Enter the saved-password reuse answer only in the laptop launcher; the deployment task receives its credentials automatically.

F5 prepares root, clusters and workers in dependency order, then deploys the selected target. Running peer releases with unchanged source are reused; changed/stopped releases are rebuilt or started from their own checkouts. Existing tracked peer debuggers are preserved, including a peer paused at a breakpoint; preparation skips its API health wait. Open separate windows with `-NewWindow` to debug different components together. Do not launch two sessions for the same component, or both worker daemons on one worker: worker preparation coordinates that pair. If an interrupted peer still has a debug ownership record, restore it using section 9. Source edits are not copied between servers; use Git when the same change must run elsewhere.

The selected component must pass its build/check before peer preparation begins. Each peer must also pass its build/check before replacement, in both Debug and Release. Go uses `go build` for the selected binary. Python sources (including shared library sources for packaged services) are compiled with the deployment image's interpreter. For a Python routing algorithm, a separate check imports the selected object and checks the existing `Algorithm` protocol: required methods must exist, accept the expected arguments, and have no duplicate definitions. This check starts no application listener or database initialization.

A failed build/check exits before the component is stopped, renamed or recreated. VS Code's project workspace sets `debug.onTaskErrors=abort`; compiler/check errors appear in the task terminal, and Debug-task errors are also linked in Problems. Fix the indicated source and run again. If you explicitly stopped a previous debugger to restart it, that stop has already restored its Release service. Runtime errors depending on actual requests are still inspected in the debugger after startup. Existing toolchains and cached images are reused.

When editing one algorithm method, replace that method's body and preserve the other methods in the class. For example, adding a second `on_cluster_report` in place of `send_to_cluster` removes the send method; the predeployment contract check rejects that class. Temporary test fields stay in your remote working copy unless you deliberately commit them.

| Key or view | Use |
|---|---|
| F9 | Add or remove a breakpoint on the selected executable line. |
| F10 | Step Over the current statement. |
| F11 | Step Into your function. |
| Shift+F11 | Step Out to its caller. |
| F5 while paused | Continue until the next breakpoint. |
| Ctrl+Shift+F5 | Save, stop, rebuild/redeploy and start the selected Debug or Release profile again. |
| Shift+F5 | Stop Debug and restore the saved service state. |
| Variables / Watch / Call Stack | Inspect values and callers while paused. |
| Debug Console | Python/Go stdout and stderr, including `print`. |
| Terminal | Build output and the selected component's service/file logs. |

The Terminal identifies the source of each followed record, such as a
container, journal, or regular log file. The Python manager writes its
records to stdout and its rotating file. The same record can appear under
both source labels. A slow Terminal has a limited display buffer. If it fills,
the viewer reports skipped chunks and Stop can still restore the service.
Read the original service log or its log file when you need the retained
records.

Python uses `justMyCode`; ordinary third-party library internals are skipped. Go Debug disables optimization/inlining. Worker management CLI profiles are separate from daemon debugging and do not restart daemons. Pausing a real distributed process can delay requests that need it.

For worker **NetManager** debugging, `waiting for NodeEngine registration` is expected during startup. The helper requests the NodeEngine start when the debug process has created its registration socket. NetManager installs policies and selects destinations; the separate Core NodeEngine collector sends telemetry after registration.

The worker helper covers both NetManager and NodeEngine if VS Code skips
`postDebugTask`. It starts restoring the saved services after three minutes
with no debug process, or about five seconds after a running debug process
exits. Service startup may take longer. A process paused at a breakpoint
continues to own its session. The helper logs progress to
`~/.cache/oakestra-debug/<repository>/worker-resume.log`.

For Python runtime errors, enable **Raised Exceptions** in the Breakpoints pane
when you need to stop before an exception handler catches the error; disable it
again when expected library exceptions are too noisy. For Go, ordinary `error`
returns are values: put the breakpoint in the relevant `if err != nil` branch.
For a recovered callback panic, break in its recovery/logging block. A handled
error can leave the process running normally; logs and watches show what was
rejected. Predeployment checks do not replace these runtime breakpoints.

**Run again:** select the desired Debug or Release profile, then press **Ctrl+Shift+F5** or use **OAK: Rebuild and Run Again** in the debug toolbar/Command Palette. It saves files, stops the old session, waits for its cleanup and starts the selected profile with its build/deployment task again. F5 in a paused session remains Continue. After updating the local control extension, reload the Oakestra window once. A breakpoint in a request handler needs an actual request through that handler; a startup breakpoint is reached when the service starts.

The rerun command confirms the session-end event and successful cleanup task.
It can proceed when both finish even if an adapter leaves its Stop API response
pending. A missing end event, failed cleanup or cleanup timeout still blocks a
new deployment and reports the error.

## 6. Run Release without breakpoints

Choose the component's **Release (no breakpoints)** profile and press F5. Or open with Release selected:

```powershell
& $dev -HostAlias $clusterAlias -Component cluster_service_manager -Mode Release
```

The selected source is rebuilt/deployed and the live log terminal remains available. Stopping the Release log viewer leaves the service running. Stop the current viewer/session before redeploying the same component. Cached toolchains are reused; changing dependency requirements can require a dependency rebuild.

## 7. Create, deploy and run Tsung from the laptop

The load-generator remote workspace offers Tsung status, attach and stop tasks; start runs from the laptop command below. Keep the debugger open and use a second PowerShell terminal in this repository. Set `$dev` as above and enter the actual application endpoint only at runtime:

```powershell
$url = Read-Host 'HTTP(S) endpoint to test'
& $dev -Action LoadRun -TargetUrl $url -ArrivalRate 5 -DurationSeconds 60 -MaxUsers 1000
```

This single command creates a private Tsung XML file on the laptop, uploads it to the chosen load generator and starts it inside the owned `oakestra-tsung` tmux session. With one configured load generator it is selected automatically; with several, use the menu or `-HostAlias`.

To create and edit a workload before running it:

```powershell
& $dev -Action LoadNew -TargetUrl $url -ArrivalRate 5 -DurationSeconds 60
# The command prints the private XML file path.
$xml = Read-Host 'Path of the XML file to edit/run'
notepad $xml
& $dev -Action LoadRun -WorkloadFile $xml
```

| Parameter | Meaning |
|---|---|
| `ArrivalRate` | New user sessions per second, not a guaranteed request rate. The generated session makes one GET. |
| `DurationSeconds` | Duration of the arrival phase; active sessions can finish afterward. |
| `MaxUsers` | Limit for the local Tsung VM. |
| `WorkloadFile` | An existing custom XML file instead of the generated GET workload. |
| `RunId` | Optional unique run name; finished results are not overwritten. |

The tmux command raises the workload's soft open-file limit to its existing hard
limit. This affects only that workload and its children. Set explicit
`idle_timeout` and `connect_timeout` values in custom XML when an overload test
must finish within a fixed time.
To bound the entire custom run, also set `duration` and `unit` on `<load>`;
the arrival phase alone does not impose that bound
([Tsung documentation](https://tsung.readthedocs.io/en/stable/conf-load.html)).
Record any sessions still active at that limit when interpreting results.

Custom XML must keep its Tsung clients local with `host="localhost" use_controller_vm="true"`. Tsung distributed Erlang/SSH client startup is outside this password-based launcher. Add a separate inventory load-generator entry to run from another machine. Use the same selected alias for status, stop and fetch:

```powershell
& $dev -Action LoadStatus
& $dev -Action LoadStop
& $dev -Action LoadFetch
```

LoadStatus reports the current run and recent output. LoadStop stops only this launcher's Tsung controller/tmux session and preserves files. LoadFetch downloads the finished run's compressed configuration, console output and native Tsung logs to `%LOCALAPPDATA%\Oakestra\Results`. A stopped run is marked interrupted rather than reported as a completed benchmark.

Generated workloads are under `%LOCALAPPDATA%\Oakestra\Workloads`; Linux results are under `/root/.cache/oakestra-debug/tsung`. These files can contain actual target addresses, so they stay outside Git. A generated file inside the checkout is allowed only under ignored `debug-guide/.runtime`. Debugger pauses and request timeouts affect load-test measurements; use Release for ordinary performance measurements.

## 8. Add a cluster or worker

1. Set up that server's ordinary Oakestra role and its correct cluster membership/networking.
2. Add a unique alias/address/hostname/role entry to the private inventory. No fixed server count exists in the launcher or peer runner.
3. Run `TrustHost`, then `Provision` for the new alias. Its password is captured in PowerShell.
4. Open the project normally. The private inventory is propagated to backend peers, and F5 includes the added role automatically.

Inventory changes describe the debug/deployment topology; they do not change NodeEngine's actual cluster association or create service instances. Each server keeps independent Git changes. The core and network helpers each own their own components.

## 9. Recover and understand the files

| What you see | What to do |
|---|---|
| Unknown component or host role | Select a choice offered by the launcher. An invalid explicit profile is rejected before the rerun command stops the current session. |
| Build or callback error | Open **Problems** or the failed task terminal. The preflight stops before deployment. Fix the reported file and run the selected profile again. |
| Hollow breakpoint or pending request | Check the Debug profile, host and saved source. Press F5 to continue a paused process. Trigger the handler again or use a startup breakpoint. |
| Another session already owns the component | Use that session's **Shift+F5** and wait for its recovery task. On one worker, choose either NodeEngine or NetManager at a time. |
| SSH password changed or VS Code Server download is pending | Reopen through the launcher. Answer **N** to replace a saved password, or open **Output → Remote - SSH** to see the server download. |
| The log viewer failed during cleanup | The restore command still attempts service recovery. Read its final status in the task terminal. |

Cancelling a Debug launch during preflight stops the selected build. If cancellation arrives during replacement, the launcher finishes that operation and restores the Release owned by that session. One Window sends the same cancellation when its SSH input closes.

After an interrupted debugger, end its adapter/process, then use the owning project's remote terminal:

```bash
python3 debug-guide/helpers/linux/console.py restore cluster_service_manager
```

On this project's worker, substitute `NetManager`. Recovery checks the selected
component and whether its debug process is still alive. If another component
owns the worker session, open that component's workspace and stop it there.

For a compile-only check, run the command for your target from its remote
checkout while its Debug session is closed.

```bash
python3 debug-guide/helpers/linux/manager.py build cluster_service_manager
bash debug-guide/helpers/linux/build-worker.sh NetManager debug
```

A successful build checks syntax and imports covered by preflight. Use a
test request to check runtime behavior before a measured Release run. A paused
live service can delay requests. A source-based manager uses files from its
checkout. If a broken edit affects startup, revert the edit before restoring
or redeploying the manager.

Backups and database resets use separate maintenance commands.

Each component has one log viewer at a time. The viewer closes each finished
reader before reconnecting after a service restart. When a peer debugger exits,
deployment preparation allows five seconds for its Release recovery before
reporting an interruption. If it reports an interruption, run the restore
command for that peer's component.

| Directory | Contents |
|---|---|
| `Develop.ps1` | The single Windows entry point for setup, editor, checks, provisioning and Tsung. |
| `helpers/windows` | Credential adapter source and its local UI extension. |
| `helpers/linux` | Source deployment, debugging, log viewing and load helpers. |
| `config` | Public component manifests and address-free inventory example. |
| `templates` | VS Code workspace templates without credentials/real lab addresses. |
| `images` | Cached development-image definitions. |
| `reports` | Structured verification records. |
| `.runtime` | Ignored generated/build/test files. |

The private inventory, SSH keys, passwords and live workload files must never be staged. Existing published Git history is not rewritten by this guide. General documentation: [Remote SSH](https://code.visualstudio.com/docs/remote/ssh), [debugging](https://code.visualstudio.com/docs/debugtest/debugging), [Tsung configuration](https://tsung.readthedocs.io/en/stable/conf-client-server.html), [Tsung command line](https://tsung.readthedocs.io/en/stable/installation.html#running).


## 10. Three-layer algorithms, timers and breakpoints

HALO now implements the base local cost model, the capacity-based root and
source-specific smooth WRR. Core NodeEngine supplies CPU, request, queue and
host-ping observations in one window; NetManager installs weights and selects
destinations. The installed equations,
wire fields and assumptions are in the
[algorithm guide](../load-balancing-docs/algorithm.md) and
[code contract](../load-balancing-docs/skeleton-implementation-low-level.md).

### Open one window per layer

The aliases are logical private-inventory aliases, not server addresses:

```powershell
$dev = '.\debug-guide\Develop.ps1'
& $dev -HostAlias oak-root -Component root_service_manager -Mode Debug -NewWindow
& $dev -HostAlias oak-cluster-a -Component cluster_service_manager -Mode Debug -NewWindow
& $dev -HostAlias oak-worker-a1 -Component NetManager -Mode Debug -NewWindow
```

Start Root, then Cluster, then Worker. Allow initialization to finish before
pausing a receiver. Select the matching **OAK: ... (F5 redeploy + attach)**
profile, or **OAK: NetManager on worker (F5 rebuild + launch)**, and press F5.
The selected component runs under its debugger; peers are prepared in Release,
and existing tracked peer debuggers are preserved. Two sessions cannot own the
same target. Do not use two windows to debug NodeEngine and NetManager on the
same worker simultaneously; use another worker for the other Go target.

Each class owns its lifecycle. In Core, `HaloTelemetry` reports every 5 seconds
and probes on an independent 30-second period by default. In Net, the cluster
and root class cycles default to 5 seconds; root also wakes for new summaries.
Change periods at the existing class construction, not by adding a timer to an
MQTT handler. Collection starts after NodeEngine identity/MQTT initialization.
An MQTT connection alone does not mean application measurements exist.

### Actual breakpoints and watch expressions

These links identify executable statements in this revision. Later edits can
move lines; use the named method as the stable reference. Watch variables after
their assignment executes. F11 crosses ordinary function calls within one
process; a receiver breakpoint in another window follows the network boundary.

| Event | File and breakpoint | Inspect |
|---|---|---|
| Cluster receive / `on_worker_report` | [cluster-service-manager/service-manager/algorithms/halo.py:106](../cluster-service-manager/service-manager/algorithms/halo.py#L106) | `worker_id`, `report.kind`, `report.sequence`; one combined telemetry report; legacy paths accepted only for upgrades |
| Cluster cycle / `tick` | [cluster-service-manager/service-manager/algorithms/halo.py:129](../cluster-service-manager/service-manager/algorithms/halo.py#L129) | `self._pending`, `self._revision`, `self._plans` |
| Capacity / `capacity` | [cluster-service-manager/service-manager/algorithms/halo_model.py:43](../cluster-service-manager/service-manager/algorithms/halo_model.py#L43) | `observation`, `duration`, then `mu`, usable limit |
| Local solve / `solve_rates` | [cluster-service-manager/service-manager/algorithms/halo_model.py:107](../cluster-service-manager/service-manager/algorithms/halo_model.py#L107) | `demand`, `capacities`, `limits`, `delays`, solved rates and multiplier |
| Cluster upward send / `send_to_root` | [cluster-service-manager/service-manager/algorithms/halo.py:202](../cluster-service-manager/service-manager/algorithms/halo.py#L202) | `summary.services`: only spare capacity, identities and overflow |
| Root receive / `on_cluster_report` | [root-service-manager/service-manager/algorithms/halo.py:151](../root-service-manager/service-manager/algorithms/halo.py#L151) | `cluster`, `report.services`, epoch/sequence |
| Root allocation / `allocate` | [root-service-manager/service-manager/algorithms/halo.py:76](../root-service-manager/service-manager/algorithms/halo.py#L76) | `summaries`, receiver spare capacity, cluster/instance shares |
| Root route recheck / `tick` | [root-service-manager/service-manager/algorithms/halo.py:224](../root-service-manager/service-manager/algorithms/halo.py#L224) | `basis`, `decisions`, `self._published_decisions` |
| Root downward send / `send_to_cluster` | [root-service-manager/service-manager/algorithms/halo.py:268](../root-service-manager/service-manager/algorithms/halo.py#L268) | `cluster`, `update.basis`, `update.services` |
| Cluster root receive / `on_root_update` | [cluster-service-manager/service-manager/algorithms/halo.py:163](../cluster-service-manager/service-manager/algorithms/halo.py#L163) | `update`, active `self._summary` basis |
| Apply queued root decision / `process_root_update` | [cluster-service-manager/service-manager/algorithms/halo.py:187](../cluster-service-manager/service-manager/algorithms/halo.py#L187) | queued `update`, current published plan; execution is on the class thread |
| Final row / `compose_row` | [cluster-service-manager/service-manager/algorithms/halo_model.py:191](../cluster-service-manager/service-manager/algorithms/halo_model.py#L191) | `plan`, `source`, `external`; local gate and final sum |
| Worker snapshot send / `publish_weights` | [cluster-service-manager/service-manager/algorithms/halo.py:471](../cluster-service-manager/service-manager/algorithms/halo.py#L471) | `worker_id`, `grouped`, `expiries`, `probes` |
| Worker downward receive / `balancingUpdateHandler` | [node-net-manager/mqtt/Balancing.go:13](../node-net-manager/mqtt/Balancing.go#L13) | `message.Payload()`, decoded `update` |
| Atomic policy validation / `Install` | [node-net-manager/balancing/halo.go:87](../node-net-manager/balancing/halo.go#L87) | `update.Rows`, expiry, new maps; old policy is kept if invalid |
| New-flow selection / `PickForSource` | [node-net-manager/balancing/halo.go:229](../node-net-manager/balancing/halo.go#L229) | source/service address, candidates, matching row and WRR scores |

Without an opt-in application, Core telemetry timers and manager messages are
still debuggable, but capacity and nonempty weight rows cannot be invented.
First calibrate a real service and generate actual source demand as below.
An unavailable row is expected for missing valid inputs or no eligible destination. With zero demand and a fresh calibrated local plan, a local capacity-proportional standby row allows the next request without reserving traffic.

Use **F9** to toggle a breakpoint, **F10** to step over, **F11** to step into,
**Shift+F11** to step out, **F5** to continue and **Shift+F5** to stop. While the
program is running, use Pause in the debug toolbar, or add a new breakpoint
and send a new request/wait for the next timer. Conditional and hit-count
breakpoints can reduce frequent stops. The thread/goroutine view identifies
which asynchronous callback or class cycle is stopped.

F5 during a paused run means Continue; it does not rebuild. To run changed
source again, use **Ctrl+Shift+F5 / OAK: Rebuild and Run Again**, which saves,
stops, waits for restore and starts the selected Debug/Release profile afresh.
Use this project command rather than a raw adapter restart: a DAP restart can
skip deployment, and an empty Go exec-mode restart request was rejected by
Delve in the verification probe. A successful compile cannot prove every
runtime callback or data-dependent operation correct.

### Worker call sites and telemetry ownership

Worker destination selection is in `node-net-manager/balancing/halo.go`.
`Install` validates complete policies and `PickForSource` performs smooth WRR.
NetManager contains no ping, report timer or upward telemetry publisher.

| Call site | Selected object |
|---|---|
| `balancing/algorithm.go` | `Default = NewSelector(&Halo{})` binds one policy for both paths. |
| `proxy/Datapath.go`, `resolveRoute` | New flows call `Default.SelectForSource`, then `Halo.PickForSource`. |
| `mqtt/Balancing.go`, `balancingUpdateHandler` | A policy calls `Default.Apply`, then `Halo.Install`. |

All worker measurements are in the Core project's single
`go_node_engine/balancing/halo_telemetry.go` class, `HaloTelemetry`. It owns
CPU/request/queue deltas, independent pings and one combined report. NodeEngine
receives probe targets from the same worker update topic NetManager receives.
It publishes `kind=telemetry`, with `instances`, `sources`, `paths`, on
`nodes/<worker-id>/net/balancing/report`. Use Core's NodeEngine Debug profile
and its manual for `Collect`, `ApplyTargets`, `pingHost` and `SendToCluster`
breakpoints. NetManager's registration server no longer starts a report loop.

The cluster HTTP receiver validates and queues one root decision. To see it
applied, set the `process_root_update` breakpoint as well as `on_root_update`.
The class loop owns composition; there is no thread per incoming HTTP update.
An identical weight refresh preserves worker WRR scores. A changed row resets
its scores; an unrelated service reusing a VIP has its own policy identity.

### Add another algorithm class

1. Add a class only at the layers the method needs, implementing the same
   `Controller` / `Algorithm` contracts. Keep computation and lifecycle state
   within each class. Reuse existing send adapters and payloads when suitable.
2. Pass the worker policy to `NewSelector` at `Default` in
   `balancing/algorithm.go`. A source-aware policy also implements
   `SourceAlgorithm`. For example, `NewSelector(&RoundRobin{})` chooses RR.
3. Select the new Python class in each `algorithms/__init__.py`. Preserve
   `start`, `stop`, `tick` and the send/receive signatures. The predeployment
   import/protocol check verifies these boundaries without starting the app.
4. Add payload fields only if needed, at both ends with validation. Do not copy
   old algorithms, add a new listener, change the packet loop or extend MongoDB
   merely to select a different class.

Keep a new algorithm independent: add its own class, implement the existing
protocol and change only that layer's factory. Reuse the transport adapters and
DTOs instead of inheriting the HALO implementation. A Go source-aware policy
implements `PickForSource` explicitly; a source-agnostic one implements `Pick`.
The selector dispatches according to those declared methods.

The added RR, WRR, Least Connections, C3 and L3 classes and their exact required
inputs are described in [the comparison-class guide](../load-balancing-docs/reference-algorithms.md).
They are available for review and isolated use; the startup factories still
select HALO. Least Connections/C3 require actual lifecycle callbacks, and L3
requires successful-RPC observations. Selecting a class alone does not supply
those missing inputs.

The component process supplies the role and existing Oakestra configuration
supplies its identity/upstream. A worker process and a cluster-controller process
may run on the same machine with their own configurations. Runtime identity
comes from registration; the debug inventory only selects which process the
editor opens. The low-level guide maps each existing identity source.

For a small coding test, temporarily add a log of existing values inside the
class you are debugging: for example Python `logging.getLogger(__name__).info(
"HALO received kind=%s seq=%s", report.kind, report.sequence)` after validation,
or Go `log.Printf("HALO rows=%d sequence=%d", len(update.Rows),
update.Sequence)` after `Install` accepts a policy. Set a breakpoint there,
rerun, inspect actual values, then remove the temporary logging. Do not add a
constant test field or synthetic measurement to production reports.

## 11. Test with a real instrumented HTTP service

Dedicated HALO/debug regression files and the example application were removed
from the current code tree after verification. Their separate private copies
are outside both repositories. The [archived HTTP workload](https://github.com/ECTLab/oakestra-net-load-balancing-project/blob/842768b7df7fec1dabec0b9014578a439baf16a0/debug-guide/examples/halo-service.go)
is one Go source file and can be retrieved from Git history when needed. It records real arrivals, queue
starts, completed processing and optional downstream attempts. Its atomic
provider file matches the Core contract. This is a functional workload, not a
latency benchmark or a provider for unrelated applications.

Build it on a prepared Linux development host, outside the application source:

```bash
mkdir -p /tmp/oakestra-halo-http
git show 842768b:debug-guide/examples/halo-service.go > /tmp/oakestra-halo-http/halo-service.go
CGO_ENABLED=0 go build -o /tmp/oakestra-halo-http/halo-service /tmp/oakestra-halo-http/halo-service.go
cat > /tmp/oakestra-halo-http/Dockerfile <<'DOCKERFILE'
FROM scratch
COPY halo-service /halo-service
ENTRYPOINT ["/halo-service"]
DOCKERFILE
```

On a host with Docker, build/tag/push this directory to **your own registry**,
or import an OCI image through your normal worker image procedure. The test
does not install a registry. Deploy through the existing Oakestra API/UI with
the actual image name, one allocated CPU core and the existing service `Env`
entry `HALO_OBSERVATIONS_PATH=/run/halo/observations.json`. Reserve control CPU;
a two-core worker in this setup admits one such one-core HALO container.

Use the normal constraints to put a target-service replica in the local cluster
and additional replicas in another cluster. When changing a retained job's
placement constraint, check the descriptor in both the root and owning cluster;
an already-existing cluster job may retain its earlier constraint. This guide
does not change the placement scheduler.

Warm each destination with actual requests before expecting capacity. For
source observations, deploy the same image as an ingress/calling service with
arguments:

```text
-work 0 -workers 256 -target http://<target-service-semantic-IP>:8080/ -target-service <full-target-job-name>
```

The default destination uses `-work 2000000 -workers 2`. The provider automatically
discovers its namespace address. This test gateway disables downstream HTTP
keepalive, so each attempt creates a new flow and exercises selection. Persistent
connections in another application keep their existing destination; HALO does
not split individual HTTP/2 requests at L3.

Use section 7's `LoadNew`, `LoadRun`, `LoadStatus`, `LoadFetch` and `LoadStop`
with the ingress's actual reachable URL. Begin below the measured local usable
capacity, then increase above it while staying below measured total receiver
capacity. Check `local` rows first and `capacity` rows with foreign destinations
after compatible root updates. Every active row must sum to one. An intentionally
excessive test can generate timeouts/503s; temporary equal excess distribution
does not guarantee stability above total capacity. Use Release for measurements.

Delete only your test application afterwards, stop its Tsung session and remove
its temporary image/artifacts if no longer needed. Preserve other applications,
database contents, cached toolchains and `.before-oak-*` backups.

## 12. Verification scope, changed files and recovery

The [dated verification record](reports/halo-verification-2026-12-08.json) separates
unit, live functional and debugger checks, including known limits. Existing
historical reports remain historical. Test fixtures never become runtime input.
The live test verifies actual message paths and normalized policies; it is not
evidence of improved P95/P99 or a global optimization guarantee.

The current three-layer debugger check uses Net's root/cluster classes and
Core's NodeEngine collector simultaneously. It inspects real CPU/request/ping
windows and reduced root decisions. A separate NetManager session follows MQTT
policy installation and source-specific selection across three candidates,
including a new breakpoint added after Continue. No application source is
edited to manufacture those values. Current counts and source revisions are in
the final dated report entry; earlier entries describe their own versions.

NodeEngine reruns also refresh the same worker's NetManager. This removes stale
port mappings that can survive an abruptly terminated runtime and direct the
next test at a deleted container. Debug preparation, Stop restoration and explicit
Release use that reset; unrelated workers and the routing equations are unaffected.

| Implementation files | Why they changed |
|---|---|
| `balancing/halo.go`, `types.go`, `algorithm.go` under `node-net-manager` | Real policy state, policy DTOs and source-aware selection through the existing contract. Telemetry and pings belong to Core. |
| `node-net-manager/proxy/Datapath.go` | Pass source namespace on cold selection; established flow behavior remains intact. |
| `node-net-manager/mqtt/Balancing.go` | Decode an incoming policy and call the selected controller; reject invalid JSON without replacing the current selector. |
| Each manager's `algorithms/halo.py`, `algorithms/types.py`; the cluster's `halo_model.py` and `halo_checks.py` | Actual cost/capacity calculations, reduced summaries, integration, bounded senders and validation. |
| `root-service-manager/service-manager/service_manager.py` | Validate/coalesce in the existing report handler; avoid one extra thread per incoming report. |
| Dedicated regression files, removed after verification | Mathematical, invalid-input, ordering, expiry, callback and concurrency cases are retained outside the code repositories. |
| `debug-guide/helpers/linux/manager.py`, `preflight.py`, `lab-run.py`, `worker.py` in both projects | Predeployment callback/protocol validation, same-target ownership protection, run-specific recovery and local network reset on NodeEngine reruns. |
| Debug-helper regression sources, removed after verification | The external regression copy still checks the guards; the actual predeployment checks remain in the helpers. |
| HTTP test application, removed from the current code tree | Retrieve its historical source into a private directory using section 11. |
| This manual, the algorithm/reference guides and the dated report | Match actual code, units, limits and reproducible use. |

The 9 December Windows fix changes only `Develop.ps1`, the Windows SSH adapter,
the local development-control extension and this project's workspace template.
It flushes short SSH input while stdin remains open, refreshes the cached adapter
when its source changes, handles simultaneous Stop/cleanup failures and resolves
Release credentials directly through the saved-password command. It changes no
application class, factory, network protocol, database or server authentication.

The separate Linux helper fix rechecks peer ownership under the existing
manager/worker locks and during peer health waits. A peer that enters Debug
during preparation is preserved. Explicit Debug/Release still refuses to take
over the same owned target; interrupted/untracked manager states still require
restore. No new lock service, listener or deployment protocol is introduced.

The comparison classes now have a separate
[extension and breakpoint guide](../load-balancing-docs/reference-algorithms.md#add-another-method-with-the-existing-contracts).
Its optional private workspace has 12 Debug/Release test profiles. These inspect
inactive comparison classes without changing the HALO startup selection or
sending test observations into the production lab.

The [Core guide](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/debug-guide/README.md)
lists only Core's measurement changes. General service structs and database
schemas are not modified. Debug tooling, production source and documentation
have separate commits so each can be reviewed independently.

Before rebooting a host, stop its active real-component debugger with Shift+F5 and wait for the restore task to finish. A paused manager can hold up workers while they register. After reboot, allow the root/cluster services to initialize and workers to reconnect. Check the relevant role from its remote terminal:

```bash
# On a root or cluster controller:
docker ps -a --format 'table {{.Names}}\t{{.Status}}'

# On a worker:
systemctl is-active nodeengine netmanager
```

Open the project again with the same `Develop.ps1` command and saved password. The launcher reuses cached tools; `Provision` is for a new/unprepared host, not a reboot. Then use the normal Debug or Release profile. F5 redeploys a component, not the Linux machine. If recovery is needed after an interrupted debugger, use the component-specific restore command in section 9; do not reset MongoDB or reinstall the platform.

Source redeployment requires the normal MongoDB, Redis and MQTT dependencies. Their intended long-running containers need an `always` or `unless-stopped` restart policy for host reboots. If an intended base container is stopped or still Created, inspect it and start that existing container without recreating its data/volumes. Stopped `.before-oak-*` containers are intentional backups; leave them stopped.

The old lab unit `oakestra-lab.service` must stay disabled in source development mode. Its `oak-boot` script can replay the stock installer about two minutes after boot, stop databases and conflict with source containers. `Provision` recognizes and disables this specific legacy unit, recording its previous state under `~/.cache/oakestra-debug/legacy-boot/`; other services are left alone. Source containers and worker systemd units provide automatic startup. Do not run the stock installer over this environment.

The load-generator workflow in section 7 also reuses Tsung and tmux after a reboot. Generate a fresh test run and fetch its results rather than assuming an old tmux session survived.

### Verification on 10 December 2026

The [verification record](reports/halo-verification-2026-12-08.json) lists the
tested revisions and results. Regression fixtures and temporary test services
are stored outside the code repositories.

| Check | Result |
|---|---|
| Backend Debug and Release | 7 baseline workflows passed for this project. Two affected workflows passed again with the fixes. |
| VS Code 1.149.1 | All 10 editor cases for this project passed, including fresh Go and Python Debug and Release runs and stepping. |
| Windows launcher and validation | Across both projects, 44 launcher cases included 12 parallel pairs. The 34 invalid-source cases failed before service replacement. |
| Breakpoints and output | Conditional and hit-count breakpoints, logpoints, threads, invalid Watch input, exceptions, stdout and stderr were checked. |
| Tsung | Both launchers created, uploaded and ran a workload, fetched results, and checked active Stop and overlap handling. |
| C3 cancellation and token ordering | Two regression cases each passed 50 runs with the Go race detector. |
| Final lab state | All 28 Release components were running across eight hosts. |

The 9 December record covers the earlier eight-host reboot and the Debug and
Release checks that followed it. The results here cover deployment and
routing behavior. Latency improvement remains a separate measurement.

The subsequent debugger stress entry in the verification record covers
overlapping launches, workspace and log-viewer concurrency, Go and Python
editor reruns, invalid-build rejection, and recovery after an interrupted
worker debugger. The 11 December recovery recheck used temporary worker
processes on the lab to exercise missing attach, a live pause beyond the
attach window, termination, and an invalid console record.
