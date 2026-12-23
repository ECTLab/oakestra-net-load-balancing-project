# HALO execution architecture

The three selected `Halo` objects own their work. Existing HTTP/MQTT adapters
carry typed messages between them. This document explains the implemented path;
[the low-level guide](skeleton-implementation-low-level.md) gives the contracts,
and [the algorithm](algorithm.md) defines the calculations.

```mermaid
flowchart TB
  C["Core HaloTelemetry: CPU, requests, queues, host pings"] -->|"one telemetry report"| M["Cluster Halo"]
  W["NetManager Halo: installed weight rows"]
  M -->|"spare after local reservation + overflow"| R["Root Halo"]
  R -->|"versioned common cluster/instance shares"| M
  M -->|"complete weight rows; update topic"| W
  M -->|"probe targets; same update topic"| C
  W -->|"WRR for a new flow"| D["Registered service instance"]
```

Root never calculates a worker's local cost row. The source cluster completes
that row using its own observations. Root receives only reduced capacities and
overflow and returns common external shares. Application traffic travels directly
through the existing overlay to the selected destination.

## Objects and startup

| Process | Selected class | Existing startup hook |
|---|---|---|
| Worker NetManager | `balancing.Halo` | `Default` routes MQTT policy updates and new-flow selection to the same policy object. |
| Cluster service manager | `algorithms.Halo` | `balancing.start()` after Mongo/MQTT initialization |
| Root service manager | `algorithms.Halo` | `balancing.start()` after Mongo initialization |

The source selection points are `balancing.Default` and each Python package's
`algorithms/__init__.py`. Managers retain their existing `python service_manager.py`
startup. The Core project starts its independent optional measurement collector;
it does not implement the cluster/root routing algorithms.

Each component process has one selected algorithm object. The root and cluster
classes share a short name, `Halo`, but live in different component packages and
processes. Their entry points determine their responsibility. Co-locating a
controller and a worker on one host does not merge their roles or state.

## A complete update

1. Core `HaloTelemetry` differences real counters across valid boundaries,
   attaches fresh cached host pings and publishes one `kind=telemetry` window on
   `nodes/<worker>/net/balancing/report`. NetManager emits no upward reports.
2. `on_worker_report` checks the envelope and counters and keeps the newest input
   per `(worker, kind)`. Only `telemetry` is emitted now; the old `paths` stream is
   accepted for rolling upgrades. QoS1 repeats cannot add the same counts a second time.
3. The cluster's own cycle joins those windows to registered source/destination
   identities. It estimates each eligible destination's capacity, prepares path
   costs and solves source rows in a fixed order for each service.
4. `send_to_root` sends spare capacity after local reservation and cluster
   overflow. One bounded sender replaces an older pending summary when necessary.
   Local computation does not wait for the root's HTTP reply.
5. Root's receiver validates/coalesces the summary. Its own loop wakes on arrival
   or its expiry-check interval, calculates common shares from current summaries,
   and sends a decision through `send_to_cluster`.
6. `on_root_update` validates and replaces one pending root decision, then wakes
   the class loop. `process_root_update` composes weights against the **published
   local summary version**. Queued worker observations have not yet replaced that
   plan. This event does not itself rerun the local optimizer or create a thread.
7. `send_to_worker` publishes a complete row snapshot. `Apply` / `Install`
   validates it atomically. The existing cold-flow selection point uses
   `SelectForSource`; the established-flow cache remains intact.

When local demand fits local capacity, the final row is local regardless of root
shares. Only overflow uses a compatible root decision. Without one, the existing
eligible local hosts receive temporary equal-host excess shares. With no eligible
local or external destination, the row is explicitly unavailable. Overload is not
a queue-stability guarantee or an implemented autoscaler.

## Input ownership

| Data | Collector | Consumer |
|---|---|---|
| Source attempt starts, outcomes and round-trip durations | Real application/gateway provider through Core | Its owning cluster |
| Whole-container CPU, verified budget and processing counters | Core runtime/collector | Its owning cluster |
| Optional enqueue-to-start observations | Real provider through Core | Its owning cluster |
| Mean host ping and observation lease | Core `HaloTelemetry`, alongside the other observations | Its owning cluster |
| Per-instance spare capacity, identity and service overflow | Cluster `Halo` | Root `Halo` |
| Common external shares and their summary basis | Root `Halo` | Source clusters |
| Final source/service rows | Source cluster `Halo` | Worker NetManager `Halo` |
| Host probe targets in the same update | Source cluster `Halo` | Worker Core `HaloTelemetry` |

An edge can originate calls without hosting the target service. Its source
namespace identifies a row; it does not acquire a destination capacity for that
service. Multiple calling instances on the same worker retain different rows.

## Concurrency and failures

Core workers have one report loop, one active probe batch and at most one report
send in flight. NetManager only validates policies and selects flow destinations.
Each Python manager has one class thread for numerical work and publication.
HTTP/MQTT receivers validate and replace pending inputs under a short lock.
The cluster keeps its local-solve deadline separate from root events, so frequent
root updates cannot postpone local work indefinitely. Root and cluster HTTP senders have one active
sender and one replaceable pending item per destination. Slow peers do not create
unbounded algorithm threads or block another layer's numerical loop.

Identical worker-policy refreshes preserve smooth-WRR scores. Changed rows
start at zero. Service ownership includes the service name and VIP, so a VIP
reused by an unrelated application does not inherit the old application's state.

Each cycle uses the inputs it took from the pending queue at its start. Reports
arriving during computation stay queued for the next cycle; they do not cancel
this consistent result. This keeps continuous reporting from preventing all
publication. The original observation expiry still limits every result.

A root reply must reference the currently published local summary. Queued worker
reports do not replace that summary. Publishing a different local summary or
reaching its expiry invalidates the old root reference.

The root checks current registrations while it has live summaries and sends
a replacement if a route change invalidates the decision. A worker's complete
update uses the earliest deadline among its available rows. A root deadline
affects the update only when a row uses an external share.

Invalid input, counter resets and missing CPU/readiness/probe data never turn
into measured zeros. The current valid snapshot has a bounded lifetime. Once a
service is managed by HALO, an expired/missing row cannot silently select Random.
Removing its last source sends an empty complete snapshot and clears old probes.

Clocks must be synchronized. The implementation admits a small future skew but
does not extend observation age merely because delivery was delayed. Runtime
defaults and validation bounds are listed in the low-level guide.

## Preserve the original data path

Only the cold selection call in `Datapath.resolveRoute` now supplies the source
namespace to `balancing.Default.SelectForSource`. Packet batching, TUN handling,
address rewriting, route indexes and established-connection revalidation are
reused. A positive weighted destination must match the current route's service,
instance number, namespace and instance address. Missing positive destinations
cause rejection, rather than deletion and renormalization.

This preserves the original flow semantics. Exact per-request shares across
persistent or multiplexed connections require an application-aware forwarder.
The archived one-file validation workload opens a new downstream connection per
attempt so the observed request and flow populations agree in that experiment.

## Adding another class

Keep the selected object at the existing factory and retain the existing
`Algorithm` / `Controller` methods. Keep the new policy's computation and state
in its own class. Reuse the existing transport adapters and data contracts.
Additional fields require matching sender and receiver contracts. No change to
the original packet loop, Core placement scheduler or database schema is needed
for a different policy that consumes these measurements and produces these rows.

Academic references: [system model](latex-reference/chapters/chapter3-1-system-model.tex),
`sec:system-model`; [cluster](latex-reference/chapters/chapter3-2-cluster-manager.tex),
`sec:cluster-manager`; [root](latex-reference/chapters/chapter3-3-root.tex), `sec:root`;
[integration](latex-reference/chapters/chapter3-4-integration.tex), `sec:integration`.
