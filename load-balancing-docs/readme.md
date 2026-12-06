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

The Random refactor changes one existing packet-selection call site: the random destination choice in `node-net-manager/proxy/Datapath.go`. The expression now calls `balancing.Default.Select`, which delegates to an `Algorithm` implementation. `Random` is the only implementation and still uses the original `rand.IntN(len(candidates))` operation.

| Added file | Purpose |
|---|---|
| [balancing/algorithm.go](../node-net-manager/balancing/algorithm.go) | `Algorithm.Pick` interface; `Selector` holds the selected object and checks its returned index |
| [balancing/random.go](../node-net-manager/balancing/random.go) | Stateless `Random` implementation using the existing candidate list |

The selected object is constructed in `algorithm.go` as `Default = NewSelector(&Random{})`. The Random selection needs no registry, environment selector or startup initialization. The input remains the existing `TableEntry` slice; its fields, ordering, serialization and database representation are unchanged. No other destination-selection algorithm or synthetic application input is supplied. The empty HALO control hooks below do not implement destination selection.

The selector returns `(index, ok)`. An empty list, a missing selected object or an out-of-range result gives `ok=false`; the caller does not choose another destination. Existing flow caching and table refresh logic remain in Oakestra's original code. `ServiceResolver.go`, the translation table, database models and placement code remain unchanged. Separate control hooks are now installed in the network managers.

### Debug the changed code

Use **OAK: NetManager on worker (F5 rebuild + launch)**. Place breakpoints at `balancing.Default.Select(...)` in `Datapath.go`, `s.algorithm.Pick(...)` in `algorithm.go`, and `rand.IntN(...)` in `random.go`. Supply actual application traffic from the load-generator server through the service-VIP/overlay path. An established flow can reuse its cached destination, so following a new selection requires a new flow. See the [development manual](../debug-guide/README.md#11-debug-netmanager-with-traffic-from-the-load-generator).

The HALO manager calculations and populated weight policies described elsewhere remain future implementation plans. The scaffold carries only empty control objects. The core repository's [existing placement contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/readme.md#existing-algorithm-class-standard) is separate from this packet-selection call.

## Implemented empty control scaffold

```text
NetManager Halo.Report() -> existing MQTT connection
  nodes/<worker>/net/balancing/report: {}
    -> cluster Halo.on_worker_report(worker_id, WorkerReport())
       -> local WorkerUpdate() -> nodes/<worker>/net/balancing/update: {}
       -> ClusterSummary() -> existing root HTTP address
          POST /api/net/balancing/report
          {cluster_address, cluster_name, summary: {}}
            -> root Halo.on_cluster_report(registered_cluster_id, ClusterSummary())
            <- ClusterUpdate(): {}
       -> cluster Halo.on_root_update(RootUpdate())
       -> WorkerUpdate() -> nodes/<worker>/net/balancing/update: {}
    -> NetManager Halo.Apply(Update())
```

The worker sends one report after each successful MQTT connection/subscription. There is no sampling interval, periodic telemetry, measurement, capacity estimate, optimization or WRR in this scaffold. `{}` is the serialized empty contract requested for this phase, not generated measurement data. Worker IDs come from the existing MQTT topic; root cluster IDs come from the existing registered-cluster collection. Worker details are not forwarded to the root.

| Code | Role |
|---|---|
| [worker halo.go](../node-net-manager/balancing/halo.go) | Empty `Report`/`Update`, `Controller` interface and selected `Halo` class |
| [worker MQTT adapter](../node-net-manager/mqtt/Balancing.go) | Marshal/report and decode/apply through the existing MQTT client |
| [cluster types](../cluster-service-manager/service-manager/algorithms/types.py), [Halo](../cluster-service-manager/service-manager/algorithms/halo.py), [selection](../cluster-service-manager/service-manager/algorithms/__init__.py) | Empty worker report, cluster summary, root update and worker update; protocol and selected class |
| [cluster MQTT adapter](../cluster-service-manager/service-manager/interfaces/mqtt_client.py) | Execute local hook; publish local output before forwarding summary in a background thread; apply returned root output |
| [root HTTP client](../cluster-service-manager/service-manager/interfaces/root_service_manager_requests.py) | Reuse root address/cluster identity; bounded HTTP timeout |
| [root types](../root-service-manager/service-manager/algorithms/types.py), [Halo](../root-service-manager/service-manager/algorithms/halo.py), [selection](../root-service-manager/service-manager/algorithms/__init__.py) | Empty summary/update; protocol and selected root class |
| [root API](../root-service-manager/service-manager/service_manager.py) | Receive summary, check existing cluster registration, invoke root class and return output |

Each new algorithm supplies one class implementing the relevant interface. Select it explicitly in that layer's existing selection location (`Control` in Go or `algorithms/__init__.py` in Python). No registry, environment selector, service, database collection or broker is added. Root and cluster callbacks are control-plane events, not calls for each application request. Future stateful implementations must handle concurrent callbacks; the current classes are stateless no-ops.

### Why these small transport additions are necessary

The old `lab/netmanager/patched/mqtt/Tablequery.go` and table parser carried policy/weights in existing service responses. The old `lab/netmanager/balancing/report.go`, however, wrote a local file for lab tools to retrieve; it was not a worker-to-cluster-to-root telemetry route. Copying it would not supply the missing upward path. Its weight conversion/calculation is not copied either.

The service-table query/cache and deployment-status routes keep their existing jobs. A report must not pretend to be a deployment or bypass a cache just to run the root. Two message names under the existing `nodes/<worker>/net/` prefix and one endpoint under the existing root `/api/net/` API reserve the control round trip without changing those routes, the translation table, MongoDB or the core repository. The cluster already subscribes to this prefix. Deployments with custom MQTT ACLs must permit these two names for the owning worker/cluster; no new listener or port is used.

The root returns to the reporting cluster over the same HTTP request, and the cluster sends the result to the reporting worker. There is no root-wide broadcast or persistent policy store yet. Local output does not wait for root availability. Missing root configuration, rejection, timeout or an invalid reply leaves current Random routing active. This is not a finished asynchronous HALO policy-publication protocol.

The existing MQTT publisher used to return `nil` after failures/timeouts; it now returns the actual error while retaining error logs. The reconnect subscription map is read under its existing lock. These small corrections are required by the new report sender; no new transport implementation is introduced.

## Scaffold verification

Production NetManager build and the existing proxy/table-cache tests passed. Reconnecting all four actual workers produced four empty reports, eight empty updates and four successful root HTTP reports. The real new hook breakpoints, locals and stepping were checked in root/cluster Python and worker Go without editing application source for the tests. All 28 source processes were restored to Release and cached tools were unchanged. This verifies the scaffold, not HALO optimization or request-level performance. See the [verification record](../debug-guide/reports/verification-2026-12-06.json).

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

The network cluster manager is not the core `cluster_manager`. The local HALO solver belongs in this repository's `cluster-service-manager`. Likewise, `root-service-manager` is distinct from the core `system_manager`.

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
