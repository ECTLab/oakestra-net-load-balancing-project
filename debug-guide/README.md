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

Remote SSH and F5 do not ask for the same saved passwords again. Workspace Trust or a newly changed SSH host key is a separate editor/host-verification decision. The launcher reuses the Oakestra window; it does not create a new window for each authentication step or close unrelated VS Code windows.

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

F5 prepares root, clusters and workers in dependency order. Running peer releases with unchanged source are reused. Changed/stopped peers are rebuilt or started from their own checkouts. Only the selected target runs under its debugger. This does not copy edited source from one server to another; use Git when the same change must run elsewhere.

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

Python uses `justMyCode`; ordinary third-party library internals are skipped. Go Debug disables optimization/inlining. Worker management CLI and Go test profiles are separate from daemon debugging and do not restart daemons. Pausing a real distributed process can delay requests that need it.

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
| `examples/go-demo` | Standalone Go HTTP example for breakpoint/stepping practice. |
| `templates` | VS Code workspace templates without credentials/real lab addresses. |
| `images` | Cached development-image definitions. |
| `reports` | Structured verification records. |
| `.runtime` | Ignored generated/build/test files. |

The private inventory, SSH keys, passwords and live workload files must never be staged. Existing published Git history is not rewritten by this guide. General documentation: [Remote SSH](https://code.visualstudio.com/docs/remote/ssh), [debugging](https://code.visualstudio.com/docs/debugtest/debugging), [Tsung configuration](https://tsung.readthedocs.io/en/stable/conf-client-server.html), [Tsung command line](https://tsung.readthedocs.io/en/stable/installation.html#running).

## 10. Finish with a first test in this project's real component

Open a cluster's `cluster_service_manager` Debug workspace. Open the remote file:

```text
cluster-service-manager/service-manager/service_manager.py
```

Immediately before `MY_PORT = os.environ.get("MY_PORT") or 10200`, add this temporary practice code yourself:

```python
def debug_demo(value):
    adjusted = value + 1
    return adjusted * 2


demo_result = debug_demo(4)
demo_result += 1
print(f"Debug test: {demo_result}", flush=True)
```

Save. Set a breakpoint on `demo_result = debug_demo(4)` and choose `OAK: cluster_service_manager (F5 redeploy + attach)`. Press F5. This startup test needs no traffic to hit the breakpoint. Use F11 to enter the function, F10 to advance and Shift+F11 to return. Watch `demo_result`: it becomes **10** after the call and **11** after the increment. Continue and confirm `Debug test: 11` in Debug Console.

Select the same component's Release profile and press Ctrl+Shift+F5; check the startup print in its log terminal without breakpoint stops. Finally remove only your practice block, save and redeploy. The guide's installation does not insert this code into the application for you.

## 11. Repeatable Go example without editing Oakestra

Open any prepared root/cluster/worker workspace, then open `debug-guide/examples/go-demo/main.go`. Choose **OAK: Go demo (Debug)**. Set a breakpoint on `result := calculate(4)` and press F5. In that remote terminal run:

```bash
curl http://localhost:18080/debug-demo
```

F11 enters `calculate`; use F10 until `adjusted` is 5, then Shift+F11 to return. Watch `result` change from 10 to 11, then Continue to receive `{"result":11}`. Each curl repeats the handler in the same session. Edit/save the example and press Ctrl+Shift+F5 to rebuild and run it from the beginning. Select **OAK: Go demo (Release; no breakpoints)** and use Ctrl+Shift+F5 to switch to a fresh normal run. This localhost-only example runs on the selected Linux host; it does not replace an Oakestra service. Stop it with Shift+F5 when finished. The actual Go daemons remain available in their worker profiles; the core scheduler profiles are Go as well.

Go extension reference: [Debugging Go programs](https://github.com/golang/vscode-go/blob/master/docs/debugging.md).

## 12. Debug an algorithm class and check a reboot

The implemented [class standard](../load-balancing-docs/readme.md#implemented-algorithm-class-standard) explains registration, inputs, selection and the exact call sites. The framework is ready; HALO, additional balancing methods, new telemetry fields and database/schema changes are separate future work.

| Remote host role | Class-test Debug profile | Breakpoint |
|---|---|---|
| Root | `OAK: root algorithm class tests (Debug)` | `root-service-manager/service-manager/algorithms/passthrough.py`, `return payload` |
| Cluster | `OAK: cluster algorithm class tests (Debug)` | `cluster-service-manager/service-manager/algorithms/passthrough.py`, `return payload` |
| Worker | `OAK: Go algorithm class tests (Debug)` | `node-net-manager/balancing/random.go`, `return rand.IntN(...)` |

Open the host through `Develop.ps1` to regenerate its workspace, choose the corresponding profile and press F5. The Python tests exercise class reuse and the existing HTTP/MQTT response hooks with database/transport calls mocked. The short Go profile runs `TestDefaultSingleReplica`; the only candidate has instance number 4 but its slice index is 0. Inspect the payload/candidates, use F11/F10/Shift+F11, then Continue until the test finishes. Successful tests print `OK` or `PASS` in Debug Console.

Each profile has a matching **`(Release; no breakpoints)`** profile. Choose it and press Ctrl+Shift+F5 to run the same test without breakpoint stops. These class-test profiles do not deploy or stop Oakestra. The real component Debug/Release profiles still prepare the other layers automatically. A breakpoint inside a live class needs a successful route response/new flow through its call site; the class tests provide a repeatable trigger without creating database records.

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
