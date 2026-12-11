# RR, WRR, Least Connections, C3, L3 and the existing HALO

## Scope and activation status

This addition implements five comparison algorithms and retains the existing
HALO implementation. It adds source files only. Existing factories, HALO files,
Core telemetry, databases, DTOs, routes, ports and debug configurations are not
edited. The active algorithm remains HALO.

**Class implementation and production activation are different steps.** RR and
WRR fit the current selection interface. Least Connections and C3 additionally
require real connection/RPC lifecycle callbacks. L3 requires an RPC observer and
a route view. Those adapters are deliberately not inserted into existing files.
The classes are not evidence that these missing production hooks already exist.

The current Net datapath chooses a destination for a new flow and preserves it
for that flow. With keepalive, a flow can carry many requests. Consequently, a
packet-level RR/WRR/L3 experiment measures distribution across flows; it must not
be reported as per-request balancing unless an actual RPC adapter supplies that
selection boundary. C3's native API operates on individual RPCs.

## Files and responsibilities

All paths below are relative to this repository.

| Method | Class and new file | Required inputs | Main methods |
| --- | --- | --- | --- |
| RR | `RoundRobin`, [round_robin.go](../node-net-manager/balancing/round_robin.go) | Existing service VIP and route candidates | `Pick`, `Reset` |
| Smooth WRR | `WeightedRoundRobin`, [weighted_round_robin.go](../node-net-manager/balancing/weighted_round_robin.go) | Same candidates, explicit static weights by namespace and instance addresses | `Configure`, `Pick`, `Reset` |
| Least Connections | `LeastConnections`, [least_connections.go](../node-net-manager/balancing/least_connections.go) | Actual upstream connection start and full closure | `Acquire`, `Release`, optional `OnDispatch` for `Pick` |
| C3 | `C3`, [c3.go](../node-net-manager/balancing/c3.go) | Real RPC completion, server processing time, queue size after completion, number of competing coordinators | `NewC3`, `Acquire`, `Complete`, `Reset`, optional `OnDispatch` |
| L3 controller | `L3`, [l3.py](../cluster-service-manager/service-manager/algorithms/l3.py) | Per-source-cluster/backend successful-RPC P99, success/failure counts, in-flight gauge and existing route identities | `start`, `stop`, `tick`, `backend_weight`, `adjust_weights`, `send_to_worker` |
| L3 sampler | `L3`, [l3.go](../node-net-manager/balancing/l3.go) | Complete L3 weight snapshots using existing `Update` | `Install`, `Apply`, `Pick` |
| HALO | Existing [worker](../node-net-manager/balancing/halo.go), [cluster](../cluster-service-manager/service-manager/algorithms/halo.py) and [root](../root-service-manager/service-manager/algorithms/halo.py) classes | Existing unified Core telemetry and reduced root summaries | Unchanged; see [algorithm.md](algorithm.md) |

[replicas.go](../node-net-manager/balancing/replicas.go) is a small shared helper.
It validates existing route entries and sorts them by instance number and
address. It preserves the original candidate index; it creates no node registry.

Each worker class implements the existing `Controller` interface. RR, WRR,
Least Connections and C3 ignore `Apply(Update)`: consuming HALO-optimized weights
would turn a baseline into a different, mixed algorithm. L3 accepts only epochs
beginning with `l3:`. HALO retains its active weights when it receives an L3
update, including an empty one.

No extra root class is added for methods whose reference algorithm has no root
optimization stage. L3 has one controller per source cluster and one sampler
per worker. Its root protocol methods intentionally publish/consume nothing.
Core continues to supply HALO measurements through its own collector. The
baseline classes and their measurement contracts belong to Net and its callers.

## Using the classes in an isolated experiment

These snippets describe caller-side use. They are not changes made to the
production startup files. `vip`, `sourceIP` and `candidates` must come from the
existing route/selection code.

### RR and WRR

```go
rr := &balancing.RoundRobin{}
index := rr.Pick(vip, candidates) // -1 means no valid destination.

wrr := &balancing.WeightedRoundRobin{}
err := wrr.Configure(jobName, vip, []balancing.Weight{
    {NamespaceIP: namespaceA, InstanceIP: instanceA, Weight: 5},
    {NamespaceIP: namespaceB, InstanceIP: instanceB, Weight: 1},
    {NamespaceIP: namespaceC, InstanceIP: instanceC, Weight: 1},
})
// Handle err before calling Pick. An omitted instance has weight 1; zero disables it.
index = wrr.Pick(vip, candidates)
```

WRR uses smooth weighted round robin: add each configured weight to its current
score, choose the largest score, then subtract the total weight from that score.
For `5:1:1`, one seven-choice cycle is `1,1,2,1,3,1,1`. A repeated identical
configuration preserves the cycle. Changed membership/configuration starts a
new cycle. Ordinary integer weights reproduce the NGINX recurrence exactly;
fractional and extreme weights use floating-point arithmetic.

Use `Default = NewSelector(&RoundRobin{})` to choose RR at startup. Use a
configured `WeightedRoundRobin` object to choose WRR. Both policy updates and
route selection go through that single worker binding.

### Least Connections

```go
lc := &balancing.LeastConnections{}
lease, err := lc.Acquire(vip, candidates)
// On success, dial candidates[lease.Index]. On failed dial OR full closure:
err = lc.Release(lease)
```

Check each error. Selection and reservation share a lock, so concurrent dials
cannot all observe the same stale zero. A connecting socket counts as reserved.
One keepalive connection retains one lease across all its requests. A TCP
half-close does not release it. Release exactly once after the whole connection
ends; duplicate or copied handles are rejected. Candidate removal does not
invalidate outstanding leases. This is unweighted Least Connections; rotating
ties are intentional. NGINX's optional weighted LC and health/retry machinery
are not claimed to be implemented by this class.

The original packet loop has no full lifecycle callback. `Pick` therefore
requires `OnDispatch` to retain the lease and connect its eventual closure to
`Release`. Without that adapter, it returns `-1` rather than inventing counts.

### C3

```go
c3, err := balancing.NewC3(balancing.C3Config{Clients: coordinatorCount})
// Check err. The caller's context bounds admission/backpressure waiting.
request, err := c3.Acquire(ctx, sourceIP, vip, candidates)
// After a real RPC to candidates[request.Index], measured outside admission wait:
err = c3.Complete(request, &balancing.C3Feedback{
    RoundTrip: rpcRoundTrip, ServiceTime: serverProcessingTime,
    QueueAfter: waitingRequestsAfterCompletion,
})
// A failed RPC with no valid server feedback instead calls Complete(request, nil).
```

`Clients` counts competing C3 coordinators using this replica group. It is not a
CPU count, connection count or a guessed worker count. For this implementation,
state is separate for each source IP and service. Bind configuration/callbacks
before concurrent use.

C3 combines replica ranking with token-based admission and CUBIC rate control.
It ranks with the authors' score `network + theta^3 * serviceTime`, where
`theta = 1 + localPending * Clients + queueAfter`. Feedback uses a new-sample
EWMA factor of `0.9`, as in the authors' simulator. `network` follows that code's
definition, RPC round trip minus server service time; it is not an ICMP ping.

An unobserved replica initially has score zero, matching the simulator. After
ranking, the first replica with a token is admitted. If none is eligible, the
caller waits or cancels. Waiting holds no feedback lock and does not stop other
replica groups. There is no random fallback, forced token or artificial clock
advance. Complete every admitted request once, including failed requests.
An admission checks cancellation before taking a token, including after a wait
for the group's lock. Admission and feedback sample time under the same lock
so token accounting follows the order of those operations.
Invalid feedback releases the reservation and returns an error without learning
invented measurements.

The timing settings depend on the implementation.

| Implementation | Rate interval | Hysteresis after a rate increase |
| --- | ---: | ---: |
| Net `NewC3` with defaults | 20 ms | 40 ms (two intervals) |
| C3 paper, Section 4 | 20 ms | 40 ms (two intervals) |
| Authors' absim CLI defaults | 10 ms | 20 ms (two intervals) |
| Standalone HTTP benchmark | 20 ms | 40 ms (two intervals) |

Net defaults to the paper's timing and keeps two hysteresis intervals when
`Interval` is customized. Set `Hysteresis` explicitly for a different value.
The class defaults to `beta=0.2` and a maximum increase of `10`. Initial rates,
the 50-token bucket and `C=4e-6` come from absim. CUBIC uses elapsed time in
milliseconds.

The Net class advances the receive-rate estimate through elapsed empty
buckets and accrues tokens at the rate active during each period. The standalone
benchmark uses the authors' reply-bucket and token accounting with the paper's
timing. Its latency and admission results apply to that benchmark coordinator.
The Net regression checks compare the score and CUBIC equations with the author
methods. [C3 paper, Section 4](https://www.usenix.org/system/files/conference/nsdi15/nsdi15-paper-suresh.pdf#page=8) · [absim CLI](https://github.com/lalithsuresh/absim/blob/348dac6afbc06532dda2d9da31808cfec5746d63/simulations/experiment.py#L312-L324)

Real C3 requires server processing-time and queue feedback. Current CPU/ping
telemetry cannot replace these values. Its `Pick` needs an `OnDispatch` adapter
that retains the request handle for completion. The current single packet loop
must not be blocked with C3 admission waiting: production activation needs a
cancellable asynchronous RPC scheduler. No such scheduler, endpoint, sidecar or
port is added here. Cassandra-specific read-repair traffic is not fabricated.

### L3

The cluster class implements the paper's P99 weighting and rate-control
algorithms. The worker samples the resulting weights with weighted randomness,
not smooth WRR. Every worker in one source cluster receives that controller's
same service rows. Different source clusters maintain separate observations.

Bind three ordinary callables before starting the controller:

| Callable | Return value / responsibility |
| --- | --- |
| `read_metrics()` | List of dictionaries: `service`, `backend`, `end` (Unix seconds), `window_seconds`, `successes`, `failures`, `p99_seconds`, `inflight`. Latency is successful-RPC latency in seconds; `inflight` is an actual outstanding-RPC gauge. |
| `read_routes()` | `(services, local_worker_ids)`. `services[existing_job_name]` contains `service_ip` and `backends`. Each existing backend/cluster key maps to a nonempty list of existing `{id, namespace_ip, instance_ip}` destinations. Worker IDs are a set read from the existing worker catalog. This is an in-memory view, not a new DB schema. |
| Optional `publish(worker_id, update)` | Use in an isolated caller. Without it, `send_to_worker` queues the existing MQTT balancing-update message. |

```python
controller = L3(read_metrics=rpc_observer.read_windows,
                read_routes=existing_route_view,
                publish=isolated_publisher)
controller.start()  # Default period: 5 seconds. stop() stops the class loop.
```

The observer must aggregate real successful-request histograms across the source
cluster before calculating P99. Averaging individual workers' P99 values is
incorrect. Default reference query windows are 10 seconds, sampled every 5.
Within one service, backend windows must have the same end and duration. A
fresh explicit idle window has zero counts and no successful P99. Missing
observer output is an error, not idle traffic. Replayed windows are never added
to EWMAs twice; changed measurements with an identical timestamp are rejected.

The current Core `WorkerReport` has no successful-RPC histogram/P99. Its totals,
CPU data and pings cannot provide this input. Accordingly, L3 does not interpret
ordinary HALO reports as L3 observations. The readers must derive identities
from existing job/route/worker data and metrics from a real RPC observer. They
must not infer P99 from TCP flow lifetimes or invent remote observations from
the root's capacity summaries.

Each L3 backend is a service deployment in a destination cluster. Its weight
is divided equally across equivalent replicas of that backend, representing a
local service balancer. This is not a claim that the original paper optimizes
each individual instance. No HALO capacity, local-first overflow rule or root
weight enters this baseline. Successful latency uses the paper's P99 directly.

The sampler copies and validates whole `Update` snapshots. Invalid input leaves
the previous valid snapshot intact until its expiry. It rejects HALO epochs,
retired producers, duplicate or older versions, malformed destinations, and invalid shares. Expired or
unconfigured policies return no destination. No random-policy fallback occurs.
The class supports the current IPv4 semantic-route contract.

L3 requires paired activation of the cluster controller and worker sampler.
Starting only the controller against workers still running HALO is not a valid
L3 deployment. Neither factory is changed by this addition.

#### Differences between the L3 paper and its repository

The paper's Algorithms 1/2 are the authority for this implementation. These
differences were checked in the PDF, not inferred from class names:

| Point | This paper-based class | Pinned authors' repository |
| --- | --- | --- |
| Successful latency | P99 | Default `l3` selects `InFlightLatency`, using a log-normal mean; `l3v2` uses P99 |
| Raw weight numerator | `1`, as Eq. (4) | `100`; this affects the exploration floor, not just scaling |
| Rate-control exponent | `1.5` | Go `3/2` evaluates to integer `1` |
| Decreasing-RPS denominators | `1 + 2*c*c`, `1 + 3*c*c` | `1 + (2*c)^2`, `1 + (3*c)^2` |
| EWMA time constants | Paper half-lives: 5 s latency/in-flight, 10 s success/RPS | The same numbers are used as e-folding times |
| Latest RPS becomes zero | Relative change is `-1` if its EWMA is positive | Code forces change to zero |
| Exactly zero success rate | Retains Algorithm 1's explicit P99 boundary | The code's inverse success term yields a floor weight |

The paper's plotted decreasing-RPS example is also inconsistent with its
pseudocode coefficients. Algorithm 2 is followed consistently here. No claim
is made that these differing versions produce identical experiments.

Startup retains the authors' initial 5-second latency, success 1, RPS 0 and
in-flight 100. To give a deterministic first update, initial priors are placed
one controller period before the first observed window end. Empty successful
latency samples converge toward the initial prior rather than becoming zero.
The failure penalty defaults to the repository's 0.6 seconds; configure it from
observed failed-request round trips for an experiment. Backend weights are
truncated to positive integers when exporting, matching TrafficSplit storage.
The `success==0` boundary and exploration floor do not prove outage avoidance;
use only destinations eligible under the platform's existing lifecycle checks.

## Add another method with the existing contracts

Give each participating stage one policy class in its existing package.
HALO uses a worker selector, a cluster controller and a root controller. A
worker-only method such as RR uses just the worker selector. Core NodeEngine
continues to supply telemetry through its own `HaloTelemetry` class.

| Layer | New class location | Existing contract | Future startup selection |
| --- | --- | --- | --- |
| Worker | `node-net-manager/balancing/<method>.go` | [`Controller`](../node-net-manager/balancing/algorithm.go) defines `Pick` and `Apply`. `SourceAlgorithm` adds optional `PickForSource`. | Pass the class to `NewSelector` at the `Default` startup binding. |
| Cluster | `cluster-service-manager/service-manager/algorithms/<method>.py` | Cluster [`Algorithm`](../cluster-service-manager/service-manager/algorithms/types.py) | Import and construct the class as `default` in the cluster [`__init__.py`](../cluster-service-manager/service-manager/algorithms/__init__.py). |
| Root | `root-service-manager/service-manager/algorithms/<method>.py` | Root [`Algorithm`](../root-service-manager/service-manager/algorithms/types.py) | Import and construct the class as `default` in the root [`__init__.py`](../root-service-manager/service-manager/algorithms/__init__.py). |

For a policy that uses current inputs, the implementation is one new class
file per affected stage and activation is one startup binding per stage.
For example, `var Default = NewSelector(&RoundRobin{})` activates RR at startup.
For Python, import the class in the package's `__init__.py` and set
`default: Algorithm = MyPolicy()`. Construction binds state and callbacks.
Start the controller loop in `start` so the Debug and Release predeployment
check can import the class to verify its interface. Methods such as LC, C3 and
L3 also need the real observers or lifecycle callbacks described above.

Reuse existing route identities and the candidate slice. Use the installed
MQTT and HTTP adapters with `Update`, `WorkerUpdate`, `WorkerReport`,
`ClusterSummary` and `RootUpdate` where their meanings fit.
`Pick` returns an index into the supplied slice, or `-1` if no destination is
eligible. A policy that ignores upstream weights implements an explicit no-op
`Apply`; it must not inherit HALO weights accidentally. A policy using the
existing row contract can validate/install its own snapshots in `Apply`.
Do not alter the packet loop, database or transport to select a class.

For Python, preserve these responsibilities in the class:

| Method | One responsibility |
| --- | --- |
| `start` / `stop` | Own and stop one class loop; a repeated start must not create another thread |
| `_run` | Schedule `tick` and log cycle failures |
| `tick` | Coordinate one cycle by calling the observation, calculation and sending methods |
| `on_worker_report` / `on_cluster_report` | Accept the message defined for that layer; do not run a second periodic loop in a route handler |
| `on_root_update` | Accept a compatible upper-layer decision when this method uses one |
| `send_to_worker` / `send_to_cluster` / `send_to_root` | Hand one complete result to the existing transport adapter |
| Named calculation methods | Calculate the documented score, capacity or weight without transport operations |

Implement only the receive/send methods in that layer's existing protocol.
L3's root-facing methods intentionally do nothing because reference L3 has no
root optimizer. Route handlers and transport adapters remain responsible for
delivery; a Python call cannot step into a remote Go process. The existing
[HALO contract](skeleton-implementation-low-level.md) maps the current message
paths and identity sources. Core continues to own its separate telemetry class.

### Follow each calculation to its reference

The source comments state the units, state changes and error/return behavior.
The following mapping identifies each calculation rather than treating a
repository's algorithm name as proof of correctness.

| Method/function | Its job | Reference boundary |
| --- | --- | --- |
| RR `Pick` | Advance one service's cursor once | Equal round robin; no weighted or health/retry claims |
| WRR `Configure` | Validate and store explicit static weights | Oakestra adapter using existing `Weight` addresses |
| WRR `Pick` | Apply one smooth recurrence | NGINX `ngx_http_upstream_get_round_robin_peer` |
| LC `Acquire` / `Release` | Reserve a minimum-count connection / release that handle once | NGINX LC principle, unweighted here; full connection lifetime is required |
| C3 `score` | Calculate `network + theta^3 * service` | Paper ranking; absim `Client.computeExpectedDelay` |
| C3 `refill` | Accrue tokens at the previous sending rate | The Net class retains the authors' 50-token cap and integrates elapsed time at the old rate. |
| C3 `receiveRate` | Close complete reply-count intervals, including idle intervals | Completed-interval accounting used by the Net class |
| C3 `updateRate` | Apply the CUBIC increase/decrease rule | Paper rate control; absim `Client.updateRates` |
| C3 `Complete` | Finish one admission and pass valid feedback to the estimate/rate steps | absim `updateEma` and `updateRates`; failed RPCs do not supply fabricated feedback |
| L3 `_average` | Update one sample's EWMA | Paper half-lives; the repository uses a different time-constant interpretation |
| L3 `backend_weight` | Calculate one backend's raw weight | Eqs. (3)-(4), Algorithm 1 |
| L3 `adjust_weights` | Adjust backend weights for an observed RPS change | Algorithm 2, including floating-point exponent `1.5` |
| L3 `_rows` | Map backend shares to existing destination rows | Equal division within an equivalent backend's replicas, an explicit Oakestra mapping |
| Go L3 `Install` / `Pick` | Accept one snapshot / draw one destination | Existing DTO validation followed by weighted randomness, not WRR |
| Existing HALO calculations | Local cost, root spare-capacity shares and integration | The proposal's [algorithm guide](algorithm.md) and bundled LaTeX labels; no C3/L3 equation is substituted |

### Debug a class without changing the production selection

The [remote-development manual](../debug-guide/README.md) covers actual HALO
F5 deployment, breakpoints and stepping. The new comparison classes remain
inactive in that production profile. A breakpoint in an inactive class will
not be reached by HALO traffic.

Use the retained verification source copy for native class debugging. Its
runner and location are described in the [verification record](reference-algorithm-verification.md#reference-versions-and-reproduction).
The retained runner also creates `reference-algorithms.code-workspace` in that
private Linux copy. Open it in the existing Oakestra Remote SSH window. It has
Debug and Release profiles for RR, WRR, LC, C3, the Go L3 sampler and Python L3
equations. F5 builds/runs the selected private test; **OAK: Rebuild and Run
Again** rebuilds it after edits. It deploys no production component. Keep edits
intended for the real project in the actual project checkout; this copy is for
inspection and isolated experiments.

For a manual build, run this from the private copy's `node-net-manager` directory:

```bash
GOWORK=off go test -c -gcflags="all=-N -l" -o balancing.test ./balancing
```

Keep the runner's `REFERENCE_TEST_DATA` environment for source-oracle cases.
The code repository and its factories remain untouched. These unit fixtures
are test inputs, not telemetry sent into the running lab. The Python profile
checks the weight equation; it does not pretend to be an integrated RPC observer.

| Class | Breakpoint after assignment | Useful locals/state |
| --- | --- | --- |
| RR | `Pick`, cursor advancement | `key`, `replicas`, `state.next`, `chosen` |
| WRR | `Pick`, winner-score subtraction | `weights`, `state.current`, `total`, `winner` |
| LC | `Acquire`, count increment; `Release`, decrement | `state.counts`, `winner`, `lease`, `*lease.released` |
| C3 | `score`; `Acquire`, token debit; `Complete`, feedback update | `theta`, `backend.tokens`, `backend.pending`, `feedback`, `backend.rate` |
| Python L3 | `backend_weight`, `adjust_weights`, then `tick` | `estimated`, `ratio`, `change`, raw/adjusted weights, rows |
| Go L3 | `Install` before the state swap; `Pick` at the draw | `update`, `algorithm.rows`, `target`, `cumulative` |

Run the Python cases with the private copy's cluster service-manager directory
on `PYTHONPATH`; break in `L3.backend_weight`, then follow `_rows` and `tick`.
The callback readers in an integrated experiment must still supply the real
metrics described above. After actual activation, a network-boundary trace uses
separate debugger windows for the sending and receiving processes.

## What verification establishes

RR advances its cursor modulo the current replica count, giving one visit per
replica per complete unchanged cycle. WRR preserves the smooth recurrence;
compiled-source traces and long-cycle counts check its allocation. LC compares
counts and increments the chosen reservation under one mutex, so the selected
count is minimal at that admission instant. Exactly-once closure handles keep
its counters from being decremented twice, including copied handles.

C3 has one pending increment per admitted handle and one decrement on its first
completion. Cancellation admits nothing. The score and CUBIC calculations are
compared with actual author-source methods. L3's formula tests independently
evaluate the paper equations; its output divides each backend share by its
replica count, so all destination shares sum to one. Boundary draws and
statistical tests check the sampler.

These checks establish the stated recurrences and tested lifecycle behavior.
They are not a general mathematical proof of convergence, stability or better
tail latency. They do not establish a latency ranking between these methods.
The production adapters described above remain necessary before an integrated
comparison can be reported.

Tests and downloaded source oracles are retained outside both code repositories
in the dissertation's `corrival/algorithm-verification` directory. The adjacent
[verification record](reference-algorithm-verification.md) lists measured checks
and protected source revisions.

## Primary references

- RR/WRR/LC: [NGINX load-balancing documentation](https://nginx.org/en/docs/http/load_balancing.html),
  [smooth RR selection source, release 1.28.0](https://github.com/nginx/nginx/blob/release-1.28.0/src/http/ngx_http_upstream_round_robin.c),
  [Least Connections source](https://github.com/nginx/nginx/blob/release-1.28.0/src/http/modules/ngx_http_upstream_least_conn_module.c).
- C3: [NSDI 2015 paper](https://www.usenix.org/conference/nsdi15/technical-sessions/presentation/suresh),
  Sections 3-4 and Algorithms 1/2, printed pp. 517-519;
  [authors' simulator](https://github.com/lalithsuresh/absim/tree/348dac6afbc06532dda2d9da31808cfec5746d63),
  `simulations/client.py` and `experiment.py`.
- L3: [Middleware 2024 paper](https://mostafaei.bitbucket.io/Publications/L3-Middleware24.pdf),
  Sections 3-4, Algorithms 1/2, Eqs. (1), (3)-(5), PDF pp. 4-7;
  [authors' source](https://github.com/oliviermichaelis/l3/tree/ea5e3ea2e559705fbed33b0ed921323fd3732062),
  `main.go`, `pkg/entry/{algorithm,backend,entry}.go`, `pkg/ewma/ewma.go`.

Older Oakestra adaptations were inspected but were not treated as the authority.
In particular, their flow-duration metrics, random fallback and altered `l3node`
variant are not copied into these classes. No Kurma, SLATE, LA-IMR or duplicate
HALO implementation is added.
