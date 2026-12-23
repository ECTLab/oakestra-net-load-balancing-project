# HALO in the networking project

This repository implements the three routing classes: the worker installs
weights and selects a destination, the cluster network manager estimates local
capacity and solves the base cost model, and the root network manager divides
overflow using remaining capacity. The companion Core project supplies real
container/request/queue/ping measurements in one report. Placement scheduling
remains a separate Core responsibility.

The implemented variant is the **base cost model with the common capacity-based
root**. It has no histogram objective, tail-cost fusion or cross-service
background-load term. The equations are described completely in
[algorithm.md](algorithm.md); reading LaTeX is optional for implementing this
revision. The bundled [LaTeX source](latex-reference/chapters/chapter3-method.tex) provides the
authoritative academic notation.

## Start with the right document

| Document | Purpose |
|---|---|
| [Algorithm](algorithm.md) | Inputs, units, equations, bounded solve, root shares, composition and WRR |
| [High-level implementation](skeleton-implementation-high-level.md) | Ownership, lifecycle and the complete event path |
| [Low-level implementation](skeleton-implementation-low-level.md) | Actual classes, methods, messages, validation and extension points |
| [Remote development manual](../debug-guide/README.md) | Project-only VS Code setup, Debug/Release, breakpoints, the real test app and Tsung |
| [Reference classes and extension standard](reference-algorithms.md) | RR, WRR, LC, C3 and L3; references, required adapters, one-class extension points and private test profiles |
| [Reference-class verification](reference-algorithm-verification.md) | Protected source, paper/source differences, executed cases and native debugger evidence |

These guides describe this networking checkout. Core's measurement details
belong to its [own guide](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/readme.md).

## Implemented algorithm class standard

| Layer | Selected object | Class | Main responsibility |
|---|---|---|---|
| Worker | `balancing.Default` | [Go Halo](../node-net-manager/balancing/halo.go) | Atomic weight installation and source-specific smooth WRR |
| Cluster | `algorithms.default` | [Cluster Halo](../cluster-service-manager/service-manager/algorithms/halo.py), built on [HaloModel](../cluster-service-manager/service-manager/algorithms/halo_model.py) and [HaloChecks](../cluster-service-manager/service-manager/algorithms/halo_checks.py) | Capacity, queue correction, local allocation, overflow and final rows |
| Root | `algorithms.default` | [Root Halo](../root-service-manager/service-manager/algorithms/halo.py) | Common external cluster and instance shares |

The worker contract is in
[balancing/algorithm.go](../node-net-manager/balancing/algorithm.go). Each Python
package defines its `Algorithm` protocol in `algorithms/types.py`. Lifecycle,
pending input, numerical work and send methods stay in the selected class.
Existing process entry points start that object once. A callback submits data;
it does not wait for the next layer's decision.

The default report/cluster intervals are five seconds. Core NodeEngine owns
the independent ping schedule, with a thirty-second default. Its lease follows the configured ping interval,
so a longer probe interval does not retain a fixed ninety-second expiry. Root
also wakes its own loop when a summary arrives. The cluster queues root
decisions and applies them on its class thread; these events do not reset its
normal local-solve deadline. These timers are not placed in
Flask routes or MQTT adapters.

## Current control paths

| Direction | Existing path | Class methods |
|---|---|---|
| Core NodeEngine to cluster | `nodes/<worker>/net/balancing/report`, kind `telemetry` | One CPU/request/queue/ping window → `on_worker_report` |
| Cluster to root | `POST /api/net/balancing/report` | `send_to_root` → `on_cluster_report` |
| Root to cluster | `POST /api/net/balancing/update` | `send_to_cluster` → `on_root_update` |
| Cluster to worker | `nodes/<worker>/net/balancing/update` | `send_to_worker` → NetManager `Apply` / `Install`; Core `HaloTelemetry.ApplyTargets` reads probes |

These balancing endpoint URLs and topic suffixes were added in the earlier
algorithm scaffold; they were not present in upstream `develop`. They reuse
existing HTTP listeners, MQTT brokers and ports. This telemetry move adds no
URL, topic or connection. No new production listener, broker, direct cluster-to-cluster control connection
or database collection is introduced. Existing route resolution still supplies
destination identities. Final policies use the existing balancing update topic;
they are not stored inside the route table or sent through a newly invented
`halo/telemetry` or `halo/decision` endpoint.

## Conditions for a meaningful experiment

The request provider must observe the actual application/gateway events. A
connection count or packet count cannot supply request success, processing or
queue counters. The archived one-file test application emitted genuine cumulative
observations; it is an optional historical workload, not a runtime source of fabricated
measurements.

The CPU model requires a verified container budget and representative processing
observations. A never-calibrated instance needs real requests before it can be
advertised. Fresh idle windows retain the last measured capacity only for the
same ready allocation. Restarting the manager loses its in-memory calibration;
perform real warm-up/calibration again when necessary. Missing measurements do
not become zeros or invented capacities.

The current worker network is an L3 tunnel. WRR selects **new flows**, while
established flows retain their destination. A persistent HTTP connection can carry
many requests. For the supplied functional experiment the gateway disables
downstream keepalive, making each attempt a new flow. General request-level
HTTP/2 or encrypted-session balancing needs an application-aware forwarding
boundary; this implementation does not claim to split those requests.

The strictly convex result concerns one bounded cost-model row. It does not prove
that real P95/P99 or the joint, changing network workload reaches a global minimum.
Use Release for performance measurements and report actual response/error data.

## Add a different algorithm

For a Python cluster algorithm, add one class/file in its `algorithms` package,
implement the existing protocol, and select it in `algorithms/__init__.py`. Do the
same in the root package when that layer's policy changes. Implement its lifecycle and receive methods through the existing protocol.
Reuse the existing transport adapters and DTOs. Keep the new class's state and
calculation separate from HALO. Keep observations, summaries and final weights explicit.

For Go, implement the worker `Controller` contract in
`node-net-manager/balancing` and pass the object to `NewSelector` at the
`Default` startup binding. A source-aware implementation also supplies
`PickForSource`. The selector sends policy updates and destination selection
to that one instance. The [Random class](../node-net-manager/balancing/random.go)
implements `Pick` and a no-op `Apply`. Use `NewSelector(&Random{})` to select it.
HALO uses uniform selection while a service is waiting for its first policy.

An algorithm producing the existing final-row contract can keep the existing
WRR worker unchanged while replacing only the controller layer it needs. Give an algorithm requiring additional observations matching
fields at both ends of the existing shared contracts. Do not add another server,
timer in a route, transport or scheduler algorithm merely to install a new cost
function. The low-level guide lists the exact contracts and factory locations.

## Thesis references

| Concern | Source and exact labels |
|---|---|
| System, attempts, ping and errors | [chapter3-1-system-model.tex](latex-reference/chapters/chapter3-1-system-model.tex): `sec:system-model`, `eq:source-demand`, `eq:ping-mean`, `eq:failure-observation` |
| CPU capacity, queue and local solve | [chapter3-2-cluster-manager.tex](latex-reference/chapters/chapter3-2-cluster-manager.tex): `eq:cpu-linear-capacity`, `eq:queue-residual`, `eq:allocation-problem`, `eq:rate-system` |
| Root | [chapter3-3-root.tex](latex-reference/chapters/chapter3-3-root.tex): `eq:receiver-set`, `eq:root-normal-weights`, `eq:foreign-conditional`, `eq:root-temporary-instance` |
| Gate, composition and WRR | [chapter3-4-integration.tex](latex-reference/chapters/chapter3-4-integration.tex): `eq:local-gate`, `eq:integrated-final`, `eq:local-temporary`, `eq:wrr` |
| Reproducible numerical fixture | [chapter3-5-example.tex](latex-reference/chapters/chapter3-5-example.tex) |

The snapshot is retained with its manifest. Historical scaffold revisions and
their verification records remain in Git; they are not current claims that
populated messages or numerical methods are still empty.
