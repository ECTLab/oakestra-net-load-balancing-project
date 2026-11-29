# Verification record

Verified on **2026-11-29** against the supplied eight-host lab. Source checkouts
started at core `f781a13` and network `0c96c27` on `lb_develop`; the development
files do not change the platform's algorithm implementation.

## This project's tested processes

| Location | Component | Instances |
|---|---|---:|
| Root | root service manager | 1 |
| Two clusters | cluster service manager on each | 2 |
| Four workers | NetManager on each | 4 |

All **7** listed network process instances were built, run under their actual
debugger, stopped at a source breakpoint, inspected through stack/variables requests,
continued, and returned to source Release. Python HTTP components additionally hit a
request-handler breakpoint. Monitor processes continued running after their startup
breakpoint. Go checks used the actual daemon/scheduler binaries, not a probe program.
Together, the two project guides cover 28 running backend process instances.

The automated checks invoked the workspace's pre-launch commands and communicated
with real debugpy/Delve DAP servers. Complete peer preparation plus selected debugging
was exercised for root `system_manager`, cluster A `cluster_service_manager`, and
worker A1 `NetManager`. Dependencies were ordinary source releases; the selected
component returned to Release after the debugger disconnected. Release execution
was also exercised without a debugger.

## Other checks

- Windows PowerShell 5.1 parsed the launch/setup scripts. Both projects' laptop
  isolated setup scripts ran successfully; repeating setup left their editor/SSH files
  unchanged. The normal VS Code settings file was unchanged by isolated setup/start.
- Daily launch reused its saved setup record and skipped installation. The launcher
  opened VS Code with separate user-data/extension paths; server preflight invokes
  no package installers.
- Connection troubleshooting found an empty CLI archive on cluster A. Its CLI
  download request timed out while the laptop reached the same endpoint with HTTP
  200. The isolated editor now always downloads server payloads locally and
  transfers them over SSH. A completed GUI bootstrap still requires the user's
  password entry/reconnection; this is separate from the tested backend DAP checks.
- Role-specific workspace preparation passed for all eight hosts: 58 generated
  workspaces across the two projects, covering every host/component/mode combination.
  Profile roles, first Debug/Release selection and source-folder paths were checked.
- The actual Windows launcher prepared core root Debug, the `.cmd` entry prepared
  worker A1 Release, and the network launcher opened cluster A's remote workspace.
  Interactive host selection also prepared the Load Generator workspace.
  Selecting a component for the wrong host role was rejected before SSH.

- Password-only SSH authenticated all eight hosts. No new SSH login key remains installed.
- Source origins for containerized Python components resolve under `/workspace/`.
- The final lab has 28 source Release backend processes, with no selected debugger
  or publicly published debugger port. Worker executables resolve to the source
  `.runtime/release` paths.
- Two clusters registered with the root; all four workers report Docker/containerd
  support after migrating the legacy configuration-field spelling. Source CLI
  help commands run from `/usr/local/bin` on all four workers.
- Root login and an authenticated applications-list request returned HTTP 200;
  the applications list was empty after reset.
- Load Generator tmux start, status and stop were exercised. A 5-second, 2-RPS API
  documentation run completed 10/10 successful requests, with zero failed or skipped
  arrivals. CSV/JSON results were retained in its ignored runtime directory.
- All six MongoDB archives were restored into isolated temporary containers and
  their application collection counts matched. Backup copies on the laptop were
  checked against the server files by SHA-256. See [backups](05-reset-and-backups.md).
- Python helper syntax, JSON/workspace parsing, task references, source paths,
  Bash syntax/LF endings and Markdown file links were checked. Editor environments
  were installed separately from runtime containers; gopls 0.24.0 and Delve 1.27.2
  were available on the seven Oakestra hosts.

## Repeat a local component check

Run on the matching Linux host, with peer releases available and no active VS Code
session owning that component:

```bash
cd /opt/oakestra-dev/oakestra-net-load-balancing-project
python3 debug-guide/scripts/check-manager.py root_service_manager
```

On a worker:

```bash
python3 debug-guide/scripts/check-go.py NetManager
```

Substitute a component listed in [the workflow](02-debug-workflow.md). These helpers
restore the selected component in a `finally` block. For normal coding use the F5
profiles, which include automatic peer preparation.

The checks verify deployment/debugging lifecycle and source reachability. Application
SLA placement, virtual-Service-IP traffic distribution and HALO performance benchmarks
remain separate experiments. The tmux smoke run measures the documentation endpoint.
The first VS Code Remote SSH connection uses its normal password/trust prompts and
installs the configured remote extensions.
