# Installed HALO contracts and code map

This guide describes this checkout, not a future scaffold. The complete equations
are in [algorithm.md](algorithm.md); process ownership is in the
[high-level guide](skeleton-implementation-high-level.md). Core request/CPU
collection is documented in the
[companion contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/skeleton-implementation-low-level.md).

## Selection and the three classes

| Layer | Source and entry points | Responsibility |
|---|---|---|
| Worker | [algorithm.go](../node-net-manager/balancing/algorithm.go): `Algorithm`, optional `SourceAlgorithm`, `Controller`, `Selector` | `Control = &Halo{}`; `Default = NewSelector(Control)` uses the same control object for policy installation and selection. `Random` remains available. |
| Worker | [halo.go](../node-net-manager/balancing/halo.go): `Run`, `Report`, `SendToCluster`, `Apply`, `PickForSource` | Own report timer, bounded callback, complete policy validation, source/service WRR and expiry. |
| Worker pings | Same [halo.go](../node-net-manager/balancing/halo.go), destination-ping section | `probeTargets` and `pingHost` are methods of the same `Halo`; independent bounded batches, successful RTT means and cache leases. |
| Cluster | [halo.py](../cluster-service-manager/service-manager/algorithms/halo.py): `start`, `stop`, `tick`, `on_worker_report`, `on_root_update`, `send_to_root`, `send_to_worker` | Receive/coalesce, local solve, summaries, root compatibility and final worker snapshots. |
| Root | [halo.py](../root-service-manager/service-manager/algorithms/halo.py): `start`, `stop`, `tick`, `on_cluster_report`, `send_to_cluster` | Receive reduced summaries, allocate external shares, send compatible versions. |

The Python selection points are the existing
[cluster factory](../cluster-service-manager/service-manager/algorithms/__init__.py)
and [root factory](../root-service-manager/service-manager/algorithms/__init__.py).
They construct the selected class once. Worker `Run` starts after NodeEngine
registration in [server.go](../node-net-manager/server/server.go).

The only new source identity passed on the packet path is in
[Datapath.go](../node-net-manager/proxy/Datapath.go): cold-flow resolution calls
`SelectForSource` with the source namespace. Existing flow caches and route
revalidation preserve established connections. HALO is flow selection, not an
HTTP parser or a request counter.

## Existing transports

| Direction | Adapter and payload |
|---|---|
| Worker to cluster | [mqtt/Balancing.go](../node-net-manager/mqtt/Balancing.go), `PublishBalancingReport`; existing `nodes/<node-id>/net/balancing/report` topic, `kind=paths`. Core also uses that topic with `kind=telemetry`. |
| Cluster receive | [interfaces/mqtt_client.py](../cluster-service-manager/service-manager/interfaces/mqtt_client.py); deserialize `WorkerReport`, call `on_worker_report`. |
| Cluster to root | [interfaces/root_service_manager_requests.py](../cluster-service-manager/service-manager/interfaces/root_service_manager_requests.py); existing balancing HTTP report adapter, `ClusterSummary`. |
| Root receive | [service_manager.py](../root-service-manager/service-manager/service_manager.py); existing registered-cluster lookup, inline bounded validation/coalescing, HTTP 202 receipt. Numerical work runs in the class thread. |
| Root to cluster | Existing balancing HTTP update adapter; `ClusterUpdate` maps to cluster `RootUpdate`. |
| Cluster to worker | Existing `nodes/<node-id>/net/balancing/update` MQTT topic; [cluster adapter](../cluster-service-manager/service-manager/interfaces/mqtt_client.py) and worker `balancingUpdateHandler`, then `Control.Apply`. |

No HALO-specific listener, port, database collection or direct cluster-to-cluster
control connection is added. The managers do not relay application requests.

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
| Path `Report` | `schema`, `kind`, `epoch`, `sequence`, `start`, `end`, `paths` | Path: `host_ip`, `rtt_seconds`, `samples`, `measured_at`, `valid_until`. |
| Core telemetry | `schema`, `kind`, `epoch`, `sequence`, `start`, `end`, `instances`, `sources` | Full source/destination fields are in the linked Core contract and `model/HALOTelemetry.go`; this receiver validates them before solving. |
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

## Numerical methods on the cluster class

| Method | Inputs and output |
|---|---|
| `capacity` | Consistent destination observation and duration -> measured `mu`, usable `U`. Reject invalid allocation/count/CPU instead of inventing capacity. |
| `estimate_instance` | Registered destination plus current observation -> identity, capacity, optional queue residual; only a fresh idle window with unchanged allocation can reuse a previous estimate. |
| `queue_residual` | Actual enqueue-to-start cohort and reference arrival rate -> nonnegative fixed correction; absent instrumentation is distinct from measured zero. |
| `source_delays` | Valid local host ping, completed path outcomes or explicit unobserved-failure assumption, destination residual -> complete fixed costs for the source's local eligible set. |
| `marginal`, `rate_at_multiplier`, `solve_rates` | Increasing marginal and nested bounded bisection -> rates and multiplier. Conservation is checked with numerical tolerance. |
| `local_plan` | Sources sorted by namespace, destinations by identity -> separate rows sharing remaining destination bounds for one service. No coupling between different services. |
| `make_summary` | Active local plans -> reduced service spare/overflow snapshot. |
| `compatible_external` | Root version basis and active published summary -> compatible service decision or `None`. Pending raw input does not by itself replace the active summary. |
| `compose_row`, `equal_host_shares` | Local-first gate and optional root shares -> complete final row; temporary local excess is equal across physical hosts, then co-located instances. At zero demand, current eligible local capacities provide a standby row with zero assigned rates. |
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
| Worker reporting | `Halo.Interval`, default 5 seconds; one in-flight sender, panic recovery; disconnected MQTT does not queue reports indefinitely. |
| Worker probing | `Halo.PingInterval`, default 30 seconds; up to 8 concurrent hosts, 3 probes each, 1-second per-probe deadline; successful samples only. Lease is three ping intervals. |
| Cluster loop | Constructor `interval_seconds=5.0`; one computation owner and a latest pending report per `(worker,kind)`. |
| Root loop | Constructor `interval_seconds=5.0`, also wakes when a summary arrives; expiry still runs on its own timer. |
| Cost parameters | Cluster constructor: `safety_margin=0.1`, `queue_weight=1.0` (kappa), `failure_penalty=1.0` seconds, `unobserved_failure_rate=0.0` explicit assumption. |
| Report/summary age | Current telemetry and control leases are bounded around 15 seconds, with at most 1 second allowed future skew. Ping age uses its independent lease. Keep server clocks synchronized. |
| Slow HTTP peer | One sender and one replaceable pending item per peer; failures are logged and later sends recover. Receive paths never wait for numerical completion. |
| Out-of-order update | Epoch/sequence/timestamp checks reject stale versions; recently retired epochs are bounded and pruned. |
| Invalid worker policy | Validate every row, address, weight and sum before atomic install. A missing positive candidate rejects selection; it is not removed followed by normalization. |
| Managed service expiry | Return unavailable. Only services not yet managed by HALO retain the original Random behavior. |
| Restart | In-memory observations and capacities must be rebuilt; never-calibrated instances require real warm-up measurements. |

Transport receipt is not proof that a new policy was computed or installed.
Class errors are logged and the previous complete policy survives only until its
expiry. A debugger pause may expire policies and disturb traffic, so use Release
for performance measurements.

## Extending and verifying

For another method, implement the same interfaces in a new worker/cluster/root
class and change only the existing factories. A worker method needing source
identity implements optional `SourceAlgorithm`; legacy `Random` need not change.
For a calculation-only variant, Python can inherit `Halo` and override
`local_plan` / `allocate`. Go can embed its control behavior, but must override
`PickForSource` when changing source-aware selection rather than only `Pick`.
Reuse transports and message types when their semantics fit. Add fields only at
both sender and receiver, with validation; do not add an example value to runtime
messages. Tests may use isolated fixtures, but production measurements must come
from actual applications, CPU accounting and probes.

The dedicated HALO and debug-helper test sources were run and then removed
from both code repositories at the user's request. They remain in a separate
private regression directory and earlier Git revisions. The existing upstream
tests stay in place. Build with `go build ./...` in `node-net-manager`; the
retained external suite was also replayed against the consolidated worker,
including the race detector and actual loopback ICMP. The
[development manual](../debug-guide/README.md) describes the live call sites
and retrieving the archived HTTP workload outside the checkout.

Exact academic references: [system-model.tex](latex-reference/system-model.tex)
`eq:source-demand`, `eq:ping-mean`, `eq:failure-observation`;
[method-cluster.tex](latex-reference/method-cluster.tex)
`eq:cpu-linear-capacity`, `eq:allocation-problem`, `eq:optimality-conditions`;
[method-root.tex](latex-reference/method-root.tex) `eq:root-normal-weights`,
`eq:root-temporary-instance`; [method-integration.tex](latex-reference/method-integration.tex)
`eq:integrated-final`, `eq:wrr`. Wire validation and leases are implementation
details rather than additional thesis equations.
