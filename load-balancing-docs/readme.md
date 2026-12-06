# HALO implementation guide for the networking project

These four documents specify HALO for this repository: cluster and root network-manager calculations, weight-table delivery, and edge WRR. They are an implementation plan. The HALO calculations, telemetry and policy messages remain proposed. Only the small NetManager Random-class refactor is implemented, as documented below.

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

This revision changes one existing production call site: the random destination choice in `node-net-manager/proxy/Datapath.go`. The expression now calls `balancing.Default.Select`, which delegates to an `Algorithm` implementation. `Random` is the only implementation and still uses the original `rand.IntN(len(candidates))` operation.

| Added file | Purpose |
|---|---|
| [balancing/algorithm.go](../node-net-manager/balancing/algorithm.go) | `Algorithm.Pick` interface; `Selector` holds the selected object and checks its returned index |
| [balancing/random.go](../node-net-manager/balancing/random.go) | Stateless `Random` implementation using the existing candidate list |

The selected object is constructed in `algorithm.go` as `Default = NewSelector(&Random{})`. There is no registry, environment selector or extra initialization in the existing startup code. The input remains the existing `TableEntry` slice; its fields, ordering, serialization and database representation are unchanged. No other algorithm or synthetic input is supplied.

The selector returns `(index, ok)`. An empty list, a missing selected object or an out-of-range result gives `ok=false`; the caller does not choose another destination. Existing flow caching and table refresh logic remain in Oakestra's original code. Root/cluster network managers and `ServiceResolver.go` are unchanged from the baseline before this class refactor.

### Debug the changed code

Use **OAK: NetManager on worker (F5 rebuild + launch)**. Place breakpoints at `balancing.Default.Select(...)` in `Datapath.go`, `s.algorithm.Pick(...)` in `algorithm.go`, and `rand.IntN(...)` in `random.go`. Supply actual application traffic from the load-generator server through the service-VIP/overlay path. An established flow can reuse its cached destination, so following a new selection requires a new flow. See the [development manual](../debug-guide/README.md#11-debug-netmanager-with-traffic-from-the-load-generator).

The HALO manager calculations and weight transport described elsewhere in these guides are future implementation plans. They are not installed by this minimal Random refactor. The core repository's [existing placement contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/readme.md#existing-algorithm-class-standard) is separate from this packet-selection call.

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

This revision updates the four existing English guides and adds the requested `latex-reference` snapshot. No HALO runtime implementation or experimental result is added. The same reference copy is supplied to both repositories for citation; each guide still specifies only its own implementation and the shared boundary contracts.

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
