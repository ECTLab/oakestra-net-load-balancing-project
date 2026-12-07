# HALO implementation guide for the networking project

These four documents specify HALO for this repository: cluster and root network-manager calculations, weight-table delivery, and edge WRR. They are an implementation plan. The HALO calculations, measurements and weight policies remain proposed. Random destination selection and the empty three-level control scaffold below are implemented.

## Baseline and scope

| Item | Baseline |
|---|---|
| Repository | `oakestra-net-load-balancing-project` |
| Inspected commit | `0f79dd9caf1b6bb944f985edd6d1911add0c37bc` |
| Review date | `2026-11-25` |
| Local method | Base cost function; no histogram blending or percentile objective |
| Root method | Normalize spare capacity after local reservation; common shares for all overflow sources |

The algorithm source is the proposed-method chapter in [chapter3.tex](latex-reference/chapter3.tex). It includes the system model and four method files. Older checkouts outside `New Fork` do not define the integration points for this guide.

## Reading order

Cross-project links identify only the shared interface or the other repository's ownership. The latest LaTeX sources, required figures, matching PDF, and integrity manifest are now bundled in [latex-reference](latex-reference/README.txt). Source links stay inside this repository; a separate Dissertation checkout is no longer required. The reference tables use English translations of section headings, exact LaTeX labels, and source-line links.

Reference entry points: [LaTeX master](latex-reference/AUTthesis.tex), [matching PDF](latex-reference/AUTthesis.pdf), and [source-integrity manifest](latex-reference/source-manifest.json).

| Existing document | Purpose |
|---|---|
| [algorithm.md](algorithm.md) | Symbols, observations, local optimization, root shares, integration, overload, and reference example |
| [skeleton-implementation-high-level.md](skeleton-implementation-high-level.md) | Component ownership, message flow, and class startup |
| [skeleton-implementation-low-level.md](skeleton-implementation-low-level.md) | Existing files, proposed files, wire contracts, and acceptance checks |

## What this checkout actually provides

## Implemented algorithm-class standard

The Random refactor changes one existing packet-selection call site: the random destination choice in `node-net-manager/proxy/Datapath.go`. The expression now calls `balancing.Default.Select`, which delegates to an `Algorithm` implementation. The worker `Halo` class embeds the existing `Random` implementation, which still uses the original `rand.IntN(len(candidates))` operation.

| Added file | Purpose |
|---|---|
| [balancing/algorithm.go](../node-net-manager/balancing/algorithm.go) | Shared `Algorithm`/`Controller`, empty `Report`/`Update`, class selection, and candidate-index validation |
| [balancing/random.go](../node-net-manager/balancing/random.go) | Stateless `Random` implementation using the existing candidate list |

The selected object is constructed in `algorithm.go` as `Default = NewSelector(Control)`. `Control` is the worker `Halo` instance; Go promotes its embedded `Random.Pick` method. The same worker object owns collection, upward sending, update reception and destination selection. No second selection implementation is added. The Random selection needs no registry, environment selector or startup initialization. The input remains the existing `TableEntry` slice; its fields, ordering, serialization and database representation are unchanged. No other destination-selection algorithm or synthetic application input is supplied. The worker class reuses Random for destination selection until a real weight policy is implemented.

The selector returns `(index, ok)`. An empty list, a missing selected object or an out-of-range result gives `ok=false`; the caller does not choose another destination. Existing flow caching and table refresh logic remain in Oakestra's original code. `ServiceResolver.go`, the translation table, database schemas and placement code remain unchanged. A small read-only helper lists IDs from the existing cluster network-node registry. Separate control hooks are now installed in the network managers.

### Debug the changed code

Use **OAK: NetManager on worker (F5 rebuild + launch)**. Place breakpoints at `balancing.Default.Select(...)` in `Datapath.go`, `s.algorithm.Pick(...)` in `algorithm.go`, and `rand.IntN(...)` in `random.go`. Supply actual application traffic from the load-generator server through the service-VIP/overlay path. An established flow can reuse its cached destination, so following a new selection requires a new flow. See the [development manual](../debug-guide/README.md#11-debug-netmanager-with-traffic-from-the-load-generator).

The HALO manager calculations and populated weight policies described elsewhere remain future implementation plans. The scaffold carries only empty control objects. The core repository's [existing placement contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/readme.md#existing-algorithm-class-standard) is separate from this packet-selection call.

## Implemented empty control scaffold

There are three layer classes, each named `Halo` in its own component. Protocol/data types are separate from these classes. `Random` is the existing selection strategy embedded in the worker class.

| Layer | Class file | Receive/collect | Send methods |
|---|---|---|---|
| Worker | [balancing/halo.go](../node-net-manager/balancing/halo.go) | `Run(ctx, send)`, `Report()`, `Apply(Update)`; promoted `Random.Pick` | `SendToCluster(send)` |
| Cluster | [algorithms/halo.py](../cluster-service-manager/service-manager/algorithms/halo.py) | `on_worker_report`, `on_root_update` | `send_to_root`, `send_to_worker` |
| Root | [algorithms/halo.py](../root-service-manager/service-manager/algorithms/halo.py) | `on_cluster_report` | `send_to_cluster` |

```text
Worker Halo.SendToCluster -> Report -> existing MQTT adapter
  nodes/<worker>/net/balancing/report: {}
    -> Cluster Halo.on_worker_report -> pending input
       -> local tick
       -> Halo.process_worker_report -> Halo.send_to_worker -> MQTT update -> Worker Halo.Apply
       -> Halo.send_to_root -> POST /api/net/balancing/report
          {cluster_address, cluster_name, summary: {}}
          -> HTTP 202 receipt (no algorithm result)
          -> Root Halo.on_cluster_report -> pending input
             -> local tick -> Halo.process_cluster_report
             -> Halo.send_to_cluster -> separate POST /api/net/balancing/update: {}
                -> HTTP 202 receipt
                -> Cluster Halo.on_root_update
                   -> Halo.send_to_worker -> MQTT update -> Worker Halo.Apply
```

The worker starts its class-owned `Run` loop after the subnetwork handshake, environment setup and completion of the NodeEngine HTTP registration response. The existing shutdown goroutine calls it after `initServer.Shutdown(...)` returns, so a report breakpoint cannot delay the registration acknowledgement. `Run` sends once immediately, then every five seconds by default; it uses the existing MQTT client even after broker reconnection. Cluster and root each own an independent five-second thread. Receivers retain the latest pending input per sender, and `tick` consumes that interval's batch outside the lock. The cluster sends one summary for its complete cycle, after local report processing. The current `process_worker_report` / `process_cluster_report` hooks send empty results, with no populated measurements, capacity model, cost calculation or WRR yet. All algorithm payloads remain `{}`. Worker identity is the existing MQTT node ID; the root receives the existing registered cluster record and an empty cluster summary, without worker details.

Worker sending runs in a Go goroutine. Cluster-to-root and root-to-cluster sending run in background threads. HTTP receivers queue their class callback and return `202`; this acknowledges receipt, not calculation completion. MQTT publishing uses the existing non-waiting paho API on the cluster. No calculation waits for a neighbouring layer's result. Transport acknowledgement/timeouts occur in the send task, away from packet selection and local calculation. Return data is an independent event, including when the original report's HTTP sender has timed out.

When a cluster cycle consumes its pending batch, it sends the local worker updates and one summary to root. A root update is applied independently and sent to the IDs in the existing cluster network-node registry. No new recipient list, database field, collection or source-worker identity is sent to the root. There is no root-wide broadcast or durable policy store in this phase. The class lock protects pending input only; future numerical state must also be protected when callbacks and a cycle share it. The scaffold currently has no numerical state.

| Existing adapter or contract file | Small integration |
|---|---|
| [worker bootstrap](../node-net-manager/server/server.go), [MQTT client](../node-net-manager/mqtt/MqttMainClient.go), [balancing adapter](../node-net-manager/mqtt/Balancing.go) | Send after existing registration; use the existing client/prefix; decode updates and call `Apply` |
| [cluster MQTT client](../cluster-service-manager/service-manager/interfaces/mqtt_client.py) | Decode report and call the class; queue class-requested worker publication |
| [cluster root client](../cluster-service-manager/service-manager/interfaces/root_service_manager_requests.py) | Existing root address/cluster identity and bounded POST; no result is read from this response |
| [cluster API](../cluster-service-manager/service-manager/service_manager.py) | Receive independent root update and queue `on_root_update` |
| [cluster Mongo adapter](../cluster-service-manager/service-manager/interfaces/mongodb_requests.py) | Read existing node IDs only |
| [root API](../root-service-manager/service-manager/service_manager.py), [cluster client](../root-service-manager/service-manager/interfaces/clusters_interface.py) | Validate existing registration, queue root callback and reuse the existing HTTP notifier for the separate update |
| [cluster types](../cluster-service-manager/service-manager/algorithms/types.py), [root types](../root-service-manager/service-manager/algorithms/types.py) | Empty dataclasses and method protocols |

Select the worker object at `Control` in `balancing/algorithm.go`; select Python objects in each `algorithms/__init__.py`. Timer startup, batching, interval configuration and adding an independent L3 class are documented in the [class lifecycle walkthrough](../debug-guide/README.md#10-three-layer-algorithms-timers-and-breakpoints). Each further algorithm implements the same layer contract in one class. There is no registry, discovery service, environment selector, broker, port or core-code change.

### Why these transport additions are needed

The old patched service table carried policy/weights downward. Its `lab/netmanager/balancing/report.go` wrote a local report for lab tools; it was not a complete telemetry route to the root. Neither that local-file report mechanism nor its weight conversion is copied.

Two message names under the existing MQTT `nodes/<worker>/net/` prefix and two endpoints under the existing managers' `/api/net/` APIs reserve the control round trip. Existing deployment notifications, table queries, caches, service addresses and flow affinity retain their jobs. The cluster already subscribes to that MQTT prefix. Custom broker ACLs must allow the two message names for the owning worker/cluster; no new listener is added.

The previous root reply was tied to the summary's HTTP request. The independent update endpoint removes that dependency. Existing MQTT error reporting and subscription locking are retained. Rejection or delivery failure leaves Random selection active; this empty scaffold does not claim populated HALO weights or durable delivery.

## Scaffold verification

Production NetManager build and the existing proxy/table-cache tests passed. Reconnecting four actual workers produced four empty reports, twelve worker updates and four independent root callbacks in the two-cluster lab. Breakpoints covered send/receive methods in all three real layer classes; locals and stepping were inspected without changing application source for the test. Holding the root before dispatch for longer than the sender HTTP timeout still allowed delivery through the independent root callback after Continue. This verifies the control scaffold, not HALO optimization or request-level balancing performance. See the [verification record](../debug-guide/reports/verification-2026-12-06.json).

The startup review also verified `subnet request → subnetwork result → first balancing report` on all four workers. The original MQTT-connect hook could report before a new worker entered the existing registry; the send now runs after registered environment setup and completion of the NodeEngine registration response, without a new readiness flag, payload or timer. A separate user-authorized one-file service test exercised real packet selection: three live instances, Tsung in tmux on the load generator, 10 HTTP 200 responses, actual Random/selector/datapath breakpoints and cleanup of the temporary service and files. The [verification record](../debug-guide/reports/verification-2026-12-06.json) distinguishes this packet test from the empty control-message tests.

## Responsibility boundary

```text
Companion core repository:
  NodeEngine -> container/request observations -> cluster network manager
This networking repository:
  NetManager -> path probes -> cluster network manager
  cluster network manager <-> root network manager
  final source rows -> NetManager WRR -> destination instance
```

This repository owns weights, path probing, and network forwarding. The core repository owns container resource measurements, CPU allocation, request-observation integration, and deployment. See the [core guide](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/readme.md) and its [telemetry production contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/skeleton-implementation-low-level.md).

The network cluster manager is not the core `cluster_manager`. The local HALO solver belongs in this repository's `cluster-service-manager`. Likewise, `root-service-manager` is distinct from the core `system_manager`. These Net processes already carry routing decisions and their MQTT/HTTP distribution; Core schedulers choose where to deploy new instances. Container CPU measurements remain in Core NodeEngine. Connecting those real measurements to the empty HALO contracts is future work, not an already implemented feed. For class methods, exact breakpoint lines and simultaneous root/cluster/worker windows, use the [three-layer debug walkthrough](../debug-guide/README.md#10-three-layer-algorithms-timers-and-breakpoints).

## Execution limits that must remain explicit

The current datapath selects a destination for a new flow and preserves an established flow's destination while that route remains in the table. Native WRR integration therefore controls flow shares. It does not necessarily control HTTP request shares under keep-alive or multiplexing.

An experiment equivalent to the request-level model needs an independent selection opportunity for each attempt. One request per connection is the simplest test arrangement. Exact control over shared connections requires request-layer selection. Flow duration, packet count, and connection outcomes do not replace request duration, application failures, or service-queue measurements.

Users may enter any cluster directly. A static host-port mapping, however, does not automatically invoke WRR. The ingress path must lead to HALO selection. This checkout has no ready `ingress.go` or request-layer gateway; ingress integration is an explicit experimental prerequisite.

## Delivery boundary

This revision updates the four existing English guides and adds the requested `latex-reference` snapshot. Only the empty control scaffold is added at runtime; no HALO calculation or experimental result is supplied. The same reference copy is supplied to both repositories for citation; each guide still specifies only its own implementation and the shared boundary contracts.

## Self-contained implementation boundary

An implementer can write this repository's cluster/root classes, policy transport, and WRR from these guides without reading the thesis. The low-level plan defines method inputs/outputs, complete message examples, validation, and lifecycle rules; the algorithm document defines every equation and branch. The LaTeX copy provides provenance, not a substitute for missing specification.

A live deployment still requires the external telemetry producer to satisfy the documented contract, an explicitly chosen request/ingress observation integration, and experiment-specific settings. Those integrations are not already present, and no universal request counter is claimed for opaque traffic. The numerical solver is deliberately unrestricted, as in the thesis.

## Exact LaTeX references

Section names below are English translations of the bundled headings. Labels are exact identifiers; source-line links identify the corresponding section in this snapshot. A parent section label is used where a subsection has no separate label. Wire formats, class paths, and startup adapters are repository-specific engineering choices.

| Subject in this document | Exact bundled section | Source labels |
|---|---|---|
| System and data ownership | [System model](latex-reference/system-model.tex#L1) (system-model.tex:1) | `sec:system-model` |
| Local manager scope | [Local weights in the cluster manager](latex-reference/method-cluster.tex#L1) (method-cluster.tex:1) | `sec:cluster-manager` |
| Root manager scope | [Root shares for external clusters and instances](latex-reference/method-root.tex#L1) (method-root.tex:1) | `sec:root` |
| Integration and forwarding | [Combining weights and executing at the edge](latex-reference/method-integration.tex#L1) (method-integration.tex:1) | `sec:integration` |
| Unified reference example | [Unified campus example](latex-reference/method-example.tex#L1) (method-example.tex:1) | `sec:unified-example` |
