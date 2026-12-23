# Installed HALO contracts and code map

This guide describes this checkout, not a future scaffold. The complete equations
are in [algorithm.md](algorithm.md); process ownership is in the
[high-level guide](skeleton-implementation-high-level.md). Core CPU/request/queue/ping
collection is documented in the
[companion contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/skeleton-implementation-low-level.md).

## Selection and the three classes

| Layer | Source and entry points | Responsibility |
|---|---|---|
| Worker | [algorithm.go](../node-net-manager/balancing/algorithm.go): `Algorithm`, optional `SourceAlgorithm`, `Controller`, `Selector` | `Default = NewSelector(&Halo{})` is the startup binding for policy installation and route selection. HALO uses the original uniform fallback before a service obtains a policy. |
| Worker | [halo.go](../node-net-manager/balancing/halo.go): `Apply`, `Install`, `PickForSource` | Complete policy validation, source/service WRR and expiry; no telemetry timer or publisher. |
| Cluster | [halo.py](../cluster-service-manager/service-manager/algorithms/halo.py): `start`, `stop`, `tick`, `on_worker_report`, `on_root_update`, `process_root_update`, `send_to_root`, `send_to_worker` | Receive/coalesce, local solve, summaries, root compatibility and final worker snapshots. |
| Cluster | [halo_model.py](../cluster-service-manager/service-manager/algorithms/halo_model.py): `capacity`, `solve_rates`, `local_plan`, `compose_row`; [halo_checks.py](../cluster-service-manager/service-manager/algorithms/halo_checks.py): `validate_payload`, `validate_decisions` | Cost model and rate solver; input checks. `Halo` inherits both, so the class above is still the one selected. |
| Root | [halo.py](../root-service-manager/service-manager/algorithms/halo.py): `start`, `stop`, `tick`, `on_cluster_report`, `send_to_cluster` | Receive reduced summaries, allocate external shares, send compatible versions. |

The Python selection points are the existing
[cluster factory](../cluster-service-manager/service-manager/algorithms/__init__.py)
and [root factory](../root-service-manager/service-manager/algorithms/__init__.py).
They construct the selected class once. NetManager has no worker report loop.
Its registration server is restored to upstream code. Core starts its sole
`balancing.HaloTelemetry` object and publishes all worker observations.

The only new source identity passed on the packet path is in
[Datapath.go](../node-net-manager/proxy/Datapath.go): cold-flow resolution calls
`SelectForSource` with the source namespace. Existing flow caches and route
revalidation preserve established connections. HALO is flow selection, not an
HTTP parser or a request counter.

## Existing transports

| Direction | Adapter and payload |
|---|---|
| Worker to cluster | Core NodeEngine publishes one combined `kind=telemetry` message on `nodes/<node-id>/net/balancing/report`. NetManager has no upward publisher. |
| Cluster receive | [interfaces/mqtt_client.py](../cluster-service-manager/service-manager/interfaces/mqtt_client.py); deserialize `WorkerReport`, call `on_worker_report`. |
| Cluster to root | [interfaces/root_service_manager_requests.py](../cluster-service-manager/service-manager/interfaces/root_service_manager_requests.py); existing balancing HTTP report adapter, `ClusterSummary`. |
| Root receive | [service_manager.py](../root-service-manager/service-manager/service_manager.py); existing registered-cluster lookup, inline bounded validation/coalescing, HTTP 202 receipt. Numerical work runs in the class thread. |
| Root to cluster | Existing balancing HTTP update adapter; `ClusterUpdate` maps to cluster `RootUpdate`. The HTTP handler calls `on_root_update` to validate/queue; the class loop calls `process_root_update` to apply it. |
| Cluster to worker | Existing `nodes/<node-id>/net/balancing/update` MQTT topic; [cluster adapter](../cluster-service-manager/service-manager/interfaces/mqtt_client.py) and NetManager `balancingUpdateHandler`, then `Control.Apply`. Core independently receives the same topic and applies only probe targets. |

The two balancing HTTP URLs and MQTT topic suffixes were added by the earlier
HALO scaffold, reusing the original HTTP/MQTT listeners and ports. No further
URL/topic is added by centralizing telemetry. No database collection or direct
cluster-to-cluster control connection is added. The managers do not relay application requests.

## Wire envelopes and identities

All payloads use `schema=1`. Unix wall-clock timestamps, intervals, RTT and queue
durations are **seconds**; CPU consumption is **core-seconds**; rates are
requests/second. Sequence numbers are positive integers scoped to an opaque
process epoch. Do not send booleans as numbers. IPv4 namespace identity separates
different callers on the same worker. A destination's `id` includes its service
and instance identity; do not use an instance number alone as a global key.

The exact typed contracts are [Go types](../node-net-manager/balancing/types.go),
[cluster DTOs](../cluster-service-manager/service-manager/algorithms/types.py)
and [root DTOs](../root-service-manager/service-manager/algorithms/types.py).

| Message | Complete top-level fields | Nested records |
|---|---|---|
| Core telemetry | `schema`, `kind`, `epoch`, `sequence`, `start`, `end`, `instances`, `sources`, `paths` | Source/destination fields are in the linked Core contract and `balancing/types.go`. Path: `host_ip`, `rtt_seconds`, `samples`, `measured_at`, `valid_until`. |
| `ClusterSummary` | `schema`, `epoch`, `sequence`, `generated_at`, `valid_until`, `services` | Service: `service`, `overflow`, `instances`. Instance: `id`, `host_id`, `namespace_ip`, `instance_ip`, `spare`. Nothing else crosses this boundary. |
| `ClusterUpdate` / `RootUpdate` | `schema`, `epoch`, `sequence`, `generated_at`, `valid_until`, `basis`, `services` | `basis[cluster_id]={epoch,sequence}`. Service: `service`, `mode`, `total_overflow`, `external_capacity`, `clusters`. Cluster: `cluster_id`, `share`, `instances`. Instance: `id`, `host_id`, `namespace_ip`, `instance_ip`, `spare`, `share`. |
| `WorkerUpdate` | `schema`, `epoch`, `sequence`, `generated_at`, `valid_until`, `rows`, `probes` | Row: `service`, `service_ip`, `source_ip`, `status`, `weights`. Weight: `id`, `namespace_ip`, `instance_ip`, `weight`. Probe: `host_ip`. |

Root modes are `no_overflow`, `capacity`, `overload`, `no_receiver`, `incomplete`. Worker row statuses
are `local`, `capacity`, `overload`, `local_fallback`, `unavailable`. Unavailable
rows have no weights. All other active rows contain positive weights summing to
one. Normal zero shares are omitted from the transmitted positive-share lists;
eligible zero-spare receivers can receive temporary excess in overload mode.

Root normal shares are common across overflow sources, not per-source network
optimizations. Raw CPU, queue, path failure counts and ping samples remain in the
owning cluster. `spare` is the margin-adjusted capacity **after the replacement
local plan**. Do not subtract old external allocations or apply the margin twice.

For a rolling upgrade the receiver still accepts old `kind=paths` envelopes.
`source_delays` reads pings from the new telemetry report and, if both versions
overlap, uses the newest measured sample for each host. New NetManager binaries
never emit the legacy stream. The cost equations and local/root allocation are unchanged.

`WorkerReport` now defaults to `kind="telemetry"`. Paths-only input is a legacy
upgrade format. Duplicate destination/source/ping records, fractional request
counts and incomplete queue pairs are rejected before replacing current input.
For per-replica outcomes, `namespace_ip` takes priority over host `instance_ip`;
replicas sharing a host must not overwrite each other's failure measurements.

The cluster root-update receiver keeps one latest pending decision. It never
waits for the local-solve lock or creates a receiver thread. `process_root_update`
runs on the class loop, applies the queued decision and publishes final rows.
Malformed root rows return HTTP 400. HTTP 202 acknowledges receipt; duplicate
versions and empty upgrade messages may be ignored without changing the policy.

## Numerical methods on the cluster class

| Method | Inputs and output |
|---|---|
| `capacity` | Consistent destination observation and duration -> measured `mu`, usable `U`. Reject invalid allocation/count/CPU instead of inventing capacity. |
| `estimate_instance` | Registered destination plus current observation -> identity, capacity, optional queue residual; only a fresh window with no processing or zero CPU time and an unchanged allocation can reuse a previous estimate. |
| `queue_residual` | Actual enqueue-to-start cohort and reference arrival rate -> nonnegative fixed correction; absent instrumentation is distinct from measured zero. |
| `source_delays` | Valid local host ping, completed path outcomes (else the last measured ratio, else the explicit unobserved-failure assumption), destination residual -> complete fixed costs for the source's local eligible set. |
| `marginal`, `rate_at_multiplier`, `solve_rates` | Increasing marginal and nested bounded bisection -> rates and multiplier. The inverse always calls `marginal`, including zero fixed delay. Conservation is checked with numerical tolerance. |
| `local_plan` | Sources sorted by namespace, destinations by identity -> separate rows sharing remaining destination bounds for one service. No coupling between different services. |
| `make_summary` | Active local plans -> reduced service spare/overflow snapshot. |
| `compatible_external` | Root version basis and active published summary -> compatible service decision or `None`. Pending raw input does not by itself replace the active summary. |
| `compose_row`, `equal_host_shares` | Local-first gate and optional root shares -> complete final row; temporary local excess is equal across physical hosts, then co-located instances. At zero demand, current eligible local capacities provide a standby row with zero assigned rates. A row whose sum passes the tolerance check is divided by that sum, so float rounding cannot publish a weight above one. |
| `publish_weights` | Active plans -> full per-worker snapshots, including one empty snapshot when the last source disappears. |

`build_plans` resolves identities through existing route/worker collections.
Destination measurements include all senders already; sender counts are not
added to destination counts. Source demand counts only locally originated
attempts. A missing cost for an eligible destination invalidates that service's
new solve; it is not silently removed and renormalized.

Root `allocate` implements the normal spare-capacity proportions and temporary
equal excess split in [algorithm.md](algorithm.md). `authorized_summary` checks
reported instances against the existing root route catalog before accepting
their capacity. The root cannot manufacture an instance from a summary alone.

## Lifecycle, limits and recovery

| Setting or bound | Current behavior |
|---|---|
| Worker reporting | Core `HaloTelemetry.Interval`, default 5 seconds; one in-flight sender, panic recovery; NetManager does not publish reports. |
| Worker probing | Core `HaloTelemetry.PingInterval`, default 30 seconds; up to 8 concurrent hosts, 3 probes each, 1-second per-probe deadline; successful samples only. Lease is three ping intervals. |
| Cluster loop | Constructor `interval_seconds=5.0`; one class thread, latest report per `(worker,kind)` and one latest root decision. Root events wake the thread without resetting the local-solve deadline. |
| Root loop | Constructor `interval_seconds=5.0`. A summary also wakes the loop. Live summaries are checked against current registrations on each cycle, and a changed decision gets a new sequence. |
| Cost parameters | Cluster constructor: `safety_margin=0.1`, `queue_weight=1.0` (kappa), `failure_penalty=1.0` seconds, `unobserved_failure_rate=0.0` explicit assumption. |
| Report/summary age | Current telemetry and control leases are bounded around 15 seconds, with at most 1 second allowed future skew. Ping age uses its independent lease. Keep server clocks synchronized. |
| Worker update expiry | Each message uses the earliest expiry of the available rows for that worker, capped at 15 seconds from generation. Rows using root shares also inherit the root deadline. |
| Slow HTTP peer | One sender and one replaceable pending item per peer; failures are logged and later sends recover. Receive paths never wait for numerical completion. |
| Out-of-order update | Epoch/sequence/timestamp checks reject stale versions; recently retired epochs are bounded and pruned. |
| Invalid worker policy | Validate every row, address, weight and sum before atomic install. Identical refreshed rows retain WRR scores; changed rows reset them. A missing positive candidate rejects selection; it is not removed followed by normalization. |
| Managed service expiry | Return unavailable. Only services not yet managed by HALO retain the original Random behavior. |
| Restart | In-memory observations and capacities must be rebuilt; never-calibrated instances require real warm-up measurements. |

Transport receipt is not proof that a new policy was computed or installed.
Each cycle publishes from one set of input reports and versions. Reports that
arrive during calculation remain queued for the next cycle. Managers do not
require a quiet input stream before publishing; expiry and version checks still
apply to the result.
Class errors are logged and the previous complete policy survives only until its
expiry. A debugger pause may expire policies and disturb traffic, so use Release
for performance measurements.

## Extending and verifying

The worker `Random` class implements both `Pick` and the no-op `Apply`, so
`Default = NewSelector(&Random{})` is a valid startup selection. Its empty-list result is
unavailable. HALO ownership is tracked by service name plus VIP, and an expired
managed row remains unavailable rather than changing policy implicitly.

For another method, use the existing interfaces and factories listed below.
Implement its own class and state, reusing the transport adapters and DTOs.
Add fields at both sender and receiver only when the new measurements require
them. Production measurements come from actual applications, CPU accounting and
probes; isolated tests remain outside the code repositories.

The dedicated HALO and debug-helper test sources were run and then removed
from both code repositories at the user's request. They remain in a separate
private regression directory and earlier Git revisions. The existing upstream
tests stay in place. Build with `go build ./...` in `node-net-manager`; the
retained external suite checks NetManager policy selection with the race
detector. Actual loopback ICMP is tested in the Core telemetry class. The
[development manual](../debug-guide/README.md) describes the live call sites
and retrieving the archived HTTP workload outside the checkout.

Exact academic references: [chapter3-1-system-model.tex](latex-reference/chapters/chapter3-1-system-model.tex)
`eq:source-demand`, `eq:ping-mean`, `eq:failure-observation`;
[chapter3-2-cluster-manager.tex](latex-reference/chapters/chapter3-2-cluster-manager.tex)
`eq:cpu-linear-capacity`, `eq:allocation-problem`, `eq:optimality-conditions`;
[chapter3-3-root.tex](latex-reference/chapters/chapter3-3-root.tex) `eq:root-normal-weights`,
`eq:root-temporary-instance`; [chapter3-4-integration.tex](latex-reference/chapters/chapter3-4-integration.tex)
`eq:integrated-final`, `eq:wrr`. Wire validation and leases are implementation
details rather than additional thesis equations.

## Changes compared with the original project

The baseline for the HALO integration is upstream `develop` commit
`51235c0976488df724f088a5e7e7e02de77e09b3`. The table lists the files that
connect HALO to the existing runtime. The
[reference class guide](reference-algorithms.md#files-and-responsibilities)
lists the independent comparison classes added later.

| Pre-existing file | Reason |
|---|---|
| [cluster-service-manager/service-manager/interfaces/mongodb_requests.py](../cluster-service-manager/service-manager/interfaces/mongodb_requests.py) | Read registered worker IDs for complete worker-policy delivery. |
| [cluster-service-manager/service-manager/interfaces/mqtt_client.py](../cluster-service-manager/service-manager/interfaces/mqtt_client.py) | Receive telemetry and publish complete weight/probe updates. |
| [cluster-service-manager/service-manager/interfaces/root_service_manager_requests.py](../cluster-service-manager/service-manager/interfaces/root_service_manager_requests.py) | Send reduced capacity summaries to the root on the existing HTTP listener. |
| [cluster-service-manager/service-manager/service_manager.py](../cluster-service-manager/service-manager/service_manager.py) | Start the selected class and receive root decisions. |
| [node-net-manager/mqtt/MqttMainClient.go](../node-net-manager/mqtt/MqttMainClient.go) | Subscribe to policy updates using the existing client and guard topic/publication operations. |
| [node-net-manager/proxy/Datapath.go](../node-net-manager/proxy/Datapath.go) | Replace the original cold-flow random choice with the selected algorithm class call. |
| [root-service-manager/service-manager/interfaces/clusters_interface.py](../root-service-manager/service-manager/interfaces/clusters_interface.py) | Send root shares to registered clusters using the existing HTTP client. |
| [root-service-manager/service-manager/service_manager.py](../root-service-manager/service-manager/service_manager.py) | Start the selected root class and receive reduced cluster reports. |

### New HALO integration files

- [cluster-service-manager/service-manager/algorithms/__init__.py](../cluster-service-manager/service-manager/algorithms/__init__.py)
- [cluster-service-manager/service-manager/algorithms/halo.py](../cluster-service-manager/service-manager/algorithms/halo.py)
- [cluster-service-manager/service-manager/algorithms/halo_checks.py](../cluster-service-manager/service-manager/algorithms/halo_checks.py)
- [cluster-service-manager/service-manager/algorithms/halo_model.py](../cluster-service-manager/service-manager/algorithms/halo_model.py)
- [cluster-service-manager/service-manager/algorithms/types.py](../cluster-service-manager/service-manager/algorithms/types.py)
- [node-net-manager/balancing/algorithm.go](../node-net-manager/balancing/algorithm.go)
- [node-net-manager/balancing/halo.go](../node-net-manager/balancing/halo.go)
- [node-net-manager/balancing/random.go](../node-net-manager/balancing/random.go)
- [node-net-manager/balancing/types.go](../node-net-manager/balancing/types.go)
- [node-net-manager/mqtt/Balancing.go](../node-net-manager/mqtt/Balancing.go)
- [root-service-manager/service-manager/algorithms/__init__.py](../root-service-manager/service-manager/algorithms/__init__.py)
- [root-service-manager/service-manager/algorithms/halo.py](../root-service-manager/service-manager/algorithms/halo.py)
- [root-service-manager/service-manager/algorithms/types.py](../root-service-manager/service-manager/algorithms/types.py)

`node-net-manager/server/server.go` is now identical to the baseline: its former
HALO startup hook was removed because reporting moved entirely to NodeEngine.
The earlier scaffold added `POST /api/net/balancing/report` at root,
`POST /api/net/balancing/update` at cluster, and MQTT `net/balancing/report` /
`net/balancing/update` suffixes. These are added routes/topics on the existing
listeners/brokers/ports, not routes that existed in the unmodified project.
This refactor adds no further endpoint, topic, port or database schema.

## Existing role, identity and parent information

The component entry point supplies the role. Oakestra registration, deployment
configuration and route records supply identity and parent addresses. No HALO
role enum, parent registry or copied configuration object is required.

| Component | Existing identity source | Existing parent/delivery source |
|---|---|---|
| Worker NetManager | `model.WorkerID`, assigned by `server.register` from NodeEngine registration | `model.NetConfig.ClusterUrl` and `ClusterMqttPort`; `NetMqttClient` connects to that cluster broker |
| Cluster service manager | `CLUSTER_ADDRESS`, `CLUSTER_NAME` from the existing deployment environment; worker IDs and instance identities from the existing local catalog | `ROOT_SERVICE_MANAGER_URL` / `ROOT_SERVICE_MANAGER_PORT`, used by `root_service_manager_requests`; worker delivery uses this cluster's existing MQTT connection |
| Root service manager | Its root component entry point; the incoming `cluster` argument is resolved from the existing registered-cluster collection | Root has no parent cluster manager. `clusters_interface` uses that record's `cluster_address` and `cluster_port` to reach a child |

The Core worker registration and telemetry sources are documented in the
[Core guide](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/skeleton-implementation-low-level.md).
The NodeEngine and NetManager registration share the assigned worker ID.
The report topic carries it, so the measurement payload does not copy it.

`epoch` and `sequence` identify a producer run and message version. They are not
replacement node/cluster identities. Root still uses Oakestra's registered
`cluster_id`; matching the returned summary version verifies which local plan
the root used.

Core's existing cluster controller also exposes its assigned `cluster_id` in
`GET /api/cluster/status`. A component needing that ID can use the existing
response. The current root exchange already binds the cluster address to its
registered record, so no additional identity query is needed for every solve.

Constructors initialize only the algorithm's own state. Read runtime identity
after normal registration, through the existing model or bound adapter. Default
objects can be constructed before worker registration or database setup.

A host can run NodeEngine, NetManager and a cluster controller together. Each
component uses its own registration/configuration and selected object. A class
should not infer its role from a machine name, test alias or address pattern.

## Adding a class with the existing contracts

| Layer | New class location | Existing selection point | Reused boundary |
|---|---|---|---|
| Worker selection | `node-net-manager/balancing/<name>.go` | `Default` in `balancing/algorithm.go` | `Controller`: `Pick`, `Apply`; optionally `SourceAlgorithm.PickForSource` |
| Cluster policy | `cluster-service-manager/service-manager/algorithms/<name>.py` | That package's `algorithms/__init__.py` | Its `Algorithm` protocol and existing worker/root transport adapters |
| Root policy | `root-service-manager/service-manager/algorithms/<name>.py` | That package's `algorithms/__init__.py` | Its `Algorithm` protocol and existing cluster transport adapter |

Change only the layers needed by the new method. A new cluster/root calculation
can continue producing the same weight rows for the existing WRR worker. Core
telemetry can stay unchanged when the same measurements are sufficient.

Maintain the declared input/output shape. With that contract preserved, callers
do not need to know the chosen implementation. A wire-format change requires
coordinated sender/receiver changes; a new algorithm selection alone does not.

Within HALO, `marginal` is the single derivative used by
`rate_at_multiplier` and `solve_rates`. The inverse no longer contains a separate
formula for zero fixed delay. It assumes the declared marginal remains
increasing on the safe rate interval.
