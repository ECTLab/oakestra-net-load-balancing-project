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
beginning with `l3:`. This separates policy streams; it is not authentication.

No extra root class is added for methods whose reference algorithm has no root
optimization stage. L3 has one controller per source cluster and one sampler
per worker. Its root protocol methods intentionally publish/consume nothing.
The Core repository needs no extra class for these additions and remains intact.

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

When activation is eventually authorized, the existing worker factory has two
linked variables: `Control` and `Default = NewSelector(Control)`. Select the
class once at startup so incoming updates and selection use the same object.
Do not replace `Control` later while `Default` still points to another object.
No activation edit is included here.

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
Invalid feedback releases the reservation and returns an error without learning
invented measurements.

Defaults use the paper's `20 ms` rate interval, `beta=0.2`, maximum increase `10`
and one-interval hysteresis. Initial rates, 50-token bucket and `C=4e-6` come from
the authors' simulator; CUBIC time is in milliseconds. The simulator's default
interval/hysteresis configuration is different and is not silently substituted.
Reply-rate estimation uses completed time buckets, including empty buckets;
token accrual integrates the rate active during each period. These explicitly
correct the simulator's bucket-index/unit ambiguity and retroactive rate accrual.
Ranking and CUBIC update equations are tested against its actual methods.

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
duplicate/old versions, malformed destinations and invalid shares. Expired or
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
