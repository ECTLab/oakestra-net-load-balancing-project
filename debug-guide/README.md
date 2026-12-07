# Oakestra network: complete remote development manual

[فارسی](README.fa.md)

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
| F10 | Step Over the current statement. |
| F11 | Step Into your function. |
| Shift+F11 | Step Out to its caller. |
| F5 while paused | Continue until the next breakpoint. |
| Ctrl+Shift+F5 | Save, stop, rebuild/redeploy and start the selected Debug or Release profile again. |
| Shift+F5 | Stop Debug and restore source Release. |
| Variables / Watch / Call Stack | Inspect values and callers while paused. |
| Debug Console | Python/Go stdout and stderr, including `print`. |
| Terminal | Build output and the selected component's service/file logs. |

Python uses `justMyCode`; ordinary third-party library internals are skipped. Go Debug disables optimization/inlining. Worker management CLI profiles are separate from daemon debugging and do not restart daemons. Pausing a real distributed process can delay requests that need it.

For worker **NetManager** debugging, the message `waiting for NodeEngine registration` is expected during startup. The helper starts the required NodeEngine peer when the registration socket is ready, even if that peer was previously stopped. Waiting for the editor or an early breakpoint does not expire after one minute. The first report is sent after the registration HTTP response completes.

If the NetManager debug target exits and closing the editor skipped `postDebugTask`, its worker helper restores the saved service states and ends the old background prelaunch task. A process paused at a breakpoint is still alive and is not restored. Helper errors are recorded in `~/.cache/oakestra-debug/<repository>/worker-resume.log`; use section 9 if an ownership record remains.

**Run again:** select the desired Debug or Release profile, then press **Ctrl+Shift+F5** or use **OAK: Rebuild and Run Again** in the debug toolbar/Command Palette. It saves files, stops the old session, waits for its cleanup and starts the selected profile with its build/deployment task again. F5 in a paused session remains Continue. After updating the local control extension, reload the Oakestra window once. A breakpoint in a request handler needs an actual request through that handler; a startup breakpoint is reached when the service starts.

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

If a password changed, run the launcher and answer N. If a breakpoint is hollow, check the selected Debug profile, remote host, saved source and whether the handler ran. A stalled editor download should use the project launcher and its laptop-download setting; do not delete caches or reinstall the platform.

After an interrupted debugger, end its adapter/process, then use the owning project's remote terminal:

```bash
python3 debug-guide/helpers/linux/console.py restore cluster_service_manager
```

On this project's worker, substitute `NetManager`. Do not use a global Docker cleanup. Backup/reset helpers are maintenance tools, not daily development steps; the launcher never resets application data.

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


## 10. Debug the three layer classes together

Paths below are relative to this network checkout; on Linux its root is `/opt/oakestra-dev/oakestra-net-load-balancing-project`. Edit the Remote SSH source, not a laptop copy.

### Why these classes belong here

For request/flow routing, the existing Net processes already contain the required execution points: NetManager selects a destination, the cluster service manager has local routes and the worker MQTT client, and the root service manager has registered clusters and cluster HTTP notifications. Keeping the three decision classes there reuses those paths. Core's schedulers place new instances; moving routing decisions there would require an extra handoff back to Net.

Container CPU measurement remains in Core's NodeEngine (`go_node_engine/model/Service.go`, `mqtt/MqttClient.go`). It is not moved into NetManager. The real measurement feed into HALO and the numerical algorithm are not implemented in this scaffold; all report/update contracts remain empty.

| Layer | Class file | Methods |
|---|---|---|
| Worker | `node-net-manager/balancing/halo.go` | `Report()` constructs the upward report; `SendToCluster(send)` queues its send; `Apply(update)` receives the result. Embedded `Random.Pick` keeps destination selection unchanged. |
| Cluster | `cluster-service-manager/service-manager/algorithms/halo.py` | `on_worker_report(worker_id, report)` receives from a worker; `send_to_root(summary)` sends upward; `on_root_update(update)` receives from root; `send_to_worker(worker_id, update)` sends downward. |
| Root | `root-service-manager/service-manager/algorithms/halo.py` | `on_cluster_report(cluster, report)` receives a registered cluster's summary; `send_to_cluster(cluster, update)` sends its independent result downward. |

`Selector` and `Random` are the worker selection helpers; `Algorithm`/`Controller` and the Python protocols define the contracts. Existing `Datapath.resolveRoute` delegates to the selector, and existing `NetMqttClient` carries the worker messages. Manager API handlers and transport functions call the classes; no additional manager class or database schema is introduced.

### Open three windows and start the receivers first

From this repository's Windows root, run the following using aliases in your private inventory. These aliases describe the prepared lab; substitute yours when adding hosts. No addresses or passwords belong in these commands or guides.

```powershell
$dev = '.\debug-guide\Develop.ps1'
& $dev -Action Open -HostAlias oak-root -Component root_service_manager -Mode Debug -NewWindow
& $dev -Action Open -HostAlias oak-cluster-a -Component cluster_service_manager -Mode Debug -NewWindow
& $dev -Action Open -HostAlias oak-worker-a1 -Component NetManager -Mode Debug -NewWindow
```

For each window press Ctrl+Shift+D and choose its exact profile:

| Window | Run and Debug profile |
|---|---|
| Root | **OAK: root_service_manager (F5 redeploy + attach)** |
| Cluster | **OAK: cluster_service_manager (F5 redeploy + attach)** |
| Worker | **OAK: NetManager on worker (F5 rebuild + launch)** |

Set the receiver breakpoints below with F9. Press F5 in Root first and let initialization finish, then Cluster and let its root registration finish, then Worker. Avoid startup breakpoints in the managers during this walkthrough: original registration APIs must be running before a worker can report. Opening a window alone does not start a debugger.

Line numbers refer to this revision; use the statement if later edits move it.

| Window | File and line | Statement / Watch |
|---|---|---|
| Worker send | `node-net-manager/mqtt/Balancing.go:20` | Publish call. Watch `report` and `string(payload)`; the serialized payload is `"{}"`. |
| Cluster receive | `cluster-service-manager/service-manager/algorithms/halo.py:14` | First call in `on_worker_report`. Watch `worker_id` and `report`. |
| Cluster send to root | Same file, line 22 | `Thread(...)`. Watch `summary`; the transport receives `asdict(summary)`. |
| Root receive | `root-service-manager/service-manager/algorithms/halo.py:12` | Call in `on_cluster_report`. Watch `cluster` and `report`. |
| Root send | Same file, line 15 | `Thread(...)`. Watch `update` and `cluster`. |
| Cluster receive from root | Cluster `halo.py:18` | Loop in `on_root_update`. Watch `update`. This line repeats for each registered worker: set its breakpoint **Hit Count** to `1`, or disable it after the first hit, then Continue. |
| Cluster send to worker | Cluster `halo.py:34` | MQTT publish call. Watch `worker_id` and `update`; it runs for both the local and root-derived update. |
| Worker receive | `node-net-manager/mqtt/Balancing.go:31` | `balancing.Control.Apply(*update)`. Watch `update`. `Apply` is empty, so use its caller. |

To see the worker class itself, add breakpoints at `balancing/halo.go:23` (`SendToCluster`) and line 18 (`Report`). The initial call is `server/server.go:208`: environment setup and the subnetwork handshake have completed, and the registration server has finished the NodeEngine HTTP response. The report runs in the existing shutdown goroutine, so pausing its breakpoint cannot hold the registration acknowledgement. Use the statement names if your local test edits have shifted these lines. No five-second sampling timer or broker-reconnect report is present yet.

A Python breakpoint on a multiline call can stop twice before the call finishes. Continue that window again before waiting for the next layer. For a single-message walkthrough, a Hit Count of `1` on the Python receiver breakpoints avoids repeated stops. Remove and re-add those breakpoints before replaying another message to reset their counts.

Continue after each inspection. A worker first receives the cluster's local update, then a separate root-derived update. Root reception and the worker's local reception can overlap; continue the stopped windows so the callback can run. The cluster's root-update loop may address other registered workers before the selected one. Empty `Report()`, `WorkerReport()`, `ClusterSummary()`, `RootUpdate()` and `{}` are expected: no test field or measurement was added.

To repeat the event while keeping all three sessions, use **Ctrl+Shift+F5 in the Worker window**. Only that target is rebuilt/restarted; the root and cluster debug sessions are preserved. When the worker is in ordinary Release and only a manager is being debugged, the original startup event can instead be replayed from that worker's SSH terminal:

```bash
systemctl stop nodeengine
systemctl restart netmanager
systemctl start nodeengine
```

This briefly interrupts that worker's overlay. Do not run those service commands over an active worker debugger. NetManager needs NodeEngine registration; restarting NetManager alone is insufficient.

F10 steps over, F11 enters a function in the same process, Shift+F11 returns, and F5 continues. For a new thread/goroutine, set a breakpoint inside its target. F11 does not cross MQTT/HTTP: the receiving window's breakpoint shows that hop. A paused process can cause transport timeouts; root returns its result through an independent callback, not the report response. Startup can still need the original APIs even though debug-peer preparation skips health waits.

Shift+F5 restores the selected target to source Release; stop each window separately when finished. Logs appear in Debug Console and the deployment/log task terminal. This three-debugger round trip and preparation while root was paused were tested on the actual servers; no application source or payload was changed for the test. Section 11 separately covers actual packet selection.

### Data contracts when you add a real parameter

No source edit is needed to test the current empty round trip. This test covers the control messages only; it does not prove a hit in `Random.Pick`. Section 11 requires real traffic through a deployed overlay service for that separate breakpoint. Use Watch or a VS Code logpoint for the parameters above. The following table tells you exactly where a later field goes; no diagnostic field or value has been inserted into the application.

| Hop | Sender contract and construction | Receiver contract |
|---|---|---|
| Worker → cluster | Go `Report` in `balancing/halo.go`; create it in `Halo.Report()` | Cluster `WorkerReport` in `algorithms/types.py`; read in `on_worker_report` |
| Cluster → root | Cluster `ClusterSummary` in `types.py`; construct in `on_worker_report`, pass to `send_to_root` | Root `ClusterSummary` in its `types.py`; read in `on_cluster_report` |
| Root → cluster | Root `ClusterUpdate` in `types.py`; construct in `on_cluster_report`, pass to `send_to_cluster` | Cluster `RootUpdate` in its `types.py`; read in `on_root_update` |
| Cluster → worker | Cluster `WorkerUpdate` in `types.py`; construct for local/root updates, pass to `send_to_worker` | Go `Update` in `balancing/halo.go`; inspect before `Apply` |

Use one matching JSON field name and type at both ends of that hop (Go JSON tag and Python dataclass attribute). Copy a value explicitly when constructing the next message; adding a dataclass field alone does not forward it. Keep worker details in the cluster and forward only the intended summary. Deploy the changed contracts on the actual sending/receiving hosts before testing; editing one server does not synchronize the other Git checkouts. Verify the value at the sender and receiver breakpoints in this table. A new field is a new change and needs its own end-to-end check.

## 11. Debug NetManager with traffic from the load generator

Open a worker's `NetManager` workspace. Choose **OAK: NetManager on worker (F5 rebuild + launch)**. The code path is `Datapath.resolveRoute` → `balancing.Default.Select` → the selected class's `Pick` method. Useful breakpoints are:

| File under `node-net-manager` | Statement | Inspect |
|---|---|---|
| `proxy/Datapath.go` | `balancing.Default.Select(...)` | `lookup.Entries`, destination service address |
| `balancing/algorithm.go` | `s.algorithm.Pick(...)` | Actual candidates and returned `index` |
| `balancing/random.go` | `return rand.IntN(...)` | Current default implementation |
| `proxy/Datapath.go` | `tableEntry := &lookup.Entries[index]` | Chosen instance/node after the assignment executes |

Generate traffic from the real load-generator server using section 7 and the deployed application's reachable endpoint. That endpoint must enter the worker's service-VIP/overlay selection path. A request to the root's Swagger page, or a direct instance address that bypasses selection, does not exercise this balancer. No test service, candidate list or sample payload is inserted by these instructions.

A separate packet-path test used one temporary Go service file derived from the old `lab/workapp/main.go`, with three real network-namespace instances registered through the existing service-manager/NetManager lifecycle APIs. Its small relay called the semantic VIP with fresh connections. Tsung on the real load generator ran in tmux and received 10 HTTP 200 responses with no HTTP errors. Actual breakpoints covered `Selector.Select`, `Random.Pick` (F11) and the selected `Datapath` entry (F10). The service, copied source/binaries, namespace processes, test port rules, cache/interest records and workload files were removed afterwards. The original old Go file was retained unchanged; no test service file is kept in this checkout. This verifies the networking path, not Core scheduling or HALO optimization.

`Pick` runs for a new flow; an established flow retains its destination. Use fresh connections when following new selections. The current default is `random`; the class framework does not yet calculate HALO weights. Pausing on a breakpoint delays the affected traffic, so use Release for performance measurements.

## 12. Debug an algorithm class and check a reboot

The [class standard](../load-balancing-docs/readme.md#implemented-algorithm-class-standard) defines `Algorithm`, `Selector` and `Random`. The selected object is constructed as `Default = NewSelector(Control)`; `Control` is the worker `Halo`, which embeds the existing `Random.Pick`. Its control sends are separate methods on the same object. No registry or environment selection is added. Test fixtures, class-test launch profiles and standalone practice programs are not part of the current guide. The repository's original upstream tests remain separate from application execution.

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
