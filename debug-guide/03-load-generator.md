# Load generation in tmux

To open the prepared Load Generator workspace from the laptop:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Development.ps1 -HostAlias oak-loadgen
```

Use **Ctrl+Shift+B** for the default tmux smoke run, or **Terminal > Run Task**
for its start/status/attach/stop tasks. The custom commands below work in its remote terminal.

Connect with `ssh oak-loadgen` and enter the root password. The runner is also
available from this project's remote VS Code terminal:

```bash
cd /opt/oakestra-dev/oakestra-net-load-balancing-project
bash debug-guide/scripts/load.sh start --url http://172.16.10.254:10000/api/docs/ --rps 5 --seconds 60
bash debug-guide/scripts/load.sh status
bash debug-guide/scripts/load.sh attach
```

Detach with **Ctrl+B**, then **D**; the load continues after SSH disconnects.
`status` shows the pane and last output. Stop only this session with:

```bash
bash debug-guide/scripts/load.sh stop
```

The example sends harmless GET requests to API documentation and checks the debug
workflow. For algorithm evaluation replace `--url` with your deployed application's
reachable ingress URL. Requesting a control-plane API does **not** exercise the
application load-balancing datapath. An application Service VIP is not necessarily
routable from this external machine; use a configured ingress path.

Both projects use the same default session name `oak-load` to avoid accidentally
doubling load. For explicitly separate runs set `OAK_LOAD_SESSION=oak-load-core`
or another name consistently for start/status/attach/stop.

The [HTTP runner](scripts/http-load.py) uses the Python standard library, performs
bounded concurrent GET requests and paces requested arrivals. Defaults are 5 RPS,
60 seconds, 4 concurrent requests and a 10-second timeout. When all slots are busy,
new arrivals are counted as skipped rather than queued indefinitely. The requested
rate can therefore differ from achieved throughput; both are reported.

Results are saved under ignored `debug-guide/.runtime/load-*/`:

- `requests.csv`: timestamp, status, latency in ms, bytes and error for each completed request.
- `summary.json`: counts, failed requests, skipped arrivals, throughput and successful-request p50/p95/p99.
- `run.log`: output retained after completion. The tmux session remains available until stopped.

The nearest-rank percentiles describe this run's successful GETs only. This is a
development traffic tool, not evidence that HALO improves tail latency. Small runs
give few samples for p99. Do not put credentials in URL query strings or tracked files.

Standalone use without tmux:

```bash
python3 debug-guide/scripts/http-load.py --url http://172.16.10.254:10000/api/docs/ --rps 2 --seconds 10 --output debug-guide/.runtime/manual
```

On a new Ubuntu load generator install the only nonstandard requirement with
`apt-get update && apt-get install -y tmux`. This does not install a separate web service.
