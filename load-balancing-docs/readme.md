# HALO implementation guide for the networking project

These four documents specify HALO for this repository: cluster and root network-manager calculations, weight-table delivery, and edge WRR. They are an implementation plan. The HALO calculations, telemetry and policy messages remain proposed. The basic class registry and native routing hooks are implemented, as documented below.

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

The class/registration pattern from the old lab is now available in this checkout. The old lab's RR, WRR, LC, C3, L3, telemetry, struct extensions, database fields, deployment scripts and extra listeners were not copied. The existing random choice remains the edge baseline; the two manager baselines return the existing response unchanged. This framework does not implement HALO or calculate weights.

| Role | Class contract and registration | Existing call point | Default |
|---|---|---|---|
| Root network manager | [algorithms](../root-service-manager/service-manager/algorithms/__init__.py), [Passthrough](../root-service-manager/service-manager/algorithms/passthrough.py) | [get_service_instances](../root-service-manager/service-manager/operations/instances_management.py), immediately before returning a successful routing response | `passthrough` |
| Cluster network manager | [algorithms](../cluster-service-manager/service-manager/algorithms/__init__.py), [Passthrough](../cluster-service-manager/service-manager/algorithms/passthrough.py) | [MQTT table-query handler](../cluster-service-manager/service-manager/interfaces/mqtt_client.py), immediately before publishing its response | `passthrough` |
| Source-edge NetManager | [Algorithm](../node-net-manager/balancing/algorithm.go), [Random](../node-net-manager/balancing/random.go) | [Datapath.resolveRoute](../node-net-manager/proxy/Datapath.go), after cache revalidation | `random` |

The root initializes its selected object after Mongo initialization and before serving requests. The cluster initializes after Mongo and before MQTT. The same object is reused for subsequent calls and is also available as `app.extensions["load_balancing_algorithm"]`. Implementations that keep state must protect it against concurrent calls. No framework lock is held while their calculation runs.

### Add one Python class

Add one file to the **owning manager's** `service-manager/algorithms` package:

```python
from . import Algorithm, register


@register
class MyAlgorithm(Algorithm):
    name = "my_algorithm"

    def run(self, payload: dict) -> dict:
        # Replace this baseline body with the calculation when it is ready.
        return payload
```

Package discovery imports the file and the decorator registers the class. There is no additional import list, switch or endpoint to edit. Duplicate names, abstract classes and unknown selected names are errors. `run` must return a dictionary; an invalid result is rejected.

The root currently receives the existing job/instance response dictionary, after its existing `_id` conversion. The cluster receives the existing `{app_name, instance_list, query_key}` dictionary. These are routing snapshots, not HALO CPU/ping telemetry windows. Preserve their current schema in this phase. Algorithms calculate from their input; database access, transport and persistence belong to the surrounding adapters.

### Add one Go implementation

Add one `.go` file to `node-net-manager/balancing`, in package `balancing`. Implement `Name`, `Pick`, `Reset` and `Forget`, then register the object from `init`. This scaffold delegates to the current baseline until its body is replaced:

```go
package balancing

import (
    "NetManager/TableEntryCache"
    "net/netip"
)

type MyAlgorithm struct{}

func init() { Register(&MyAlgorithm{}) }
func (*MyAlgorithm) Name() string { return "my_algorithm" }
func (*MyAlgorithm) Pick(ip netip.Addr, entries []TableEntryCache.TableEntry) int {
    return (&Random{}).Pick(ip, entries)
}
func (*MyAlgorithm) Reset(jobName string)  {}
func (*MyAlgorithm) Forget(jobName string) {}
```

`Pick` returns a **slice index**, not `Instancenumber`. An instance number may be sparse. The inputs are the existing `TableEntry` values and destination service address; no candidate/telemetry struct was added. Their order is the translation table's existing order. Treat the entries and their nested fields as read-only; do not sort the shared slice in place.

Keep persistent selection state under the entries' `JobName`. The resolver invokes `Reset(jobName)` after a successful table installation/refresh or an instance removal, and `Forget(jobName)` after removing that job's entries. The registry invokes these callbacks outside its lock. A rejected or empty candidate list produces no destination; it does not silently select another replica.

The hook runs for a new flow or a route that cannot be revalidated. Cached flows retain their existing destination, including after a table refresh while that destination remains present. This preserves TCP flow affinity and the existing fast path. A selection is not a measurement of an individual HTTP request.

### Select the implementation at process startup

| Target process environment variable | Default | Selection scope |
|---|---|---|
| `OAK_ROOT_ALGORITHM` | `passthrough` | One root service-manager process |
| `OAK_CLUSTER_ALGORITHM` | `passthrough` | One cluster service-manager process |
| `OAK_EDGE_ALGORITHM` | `random` | One NetManager process |

Set the variable in the target process's deployment environment and restart/redeploy it. For a controller, that is the service container's environment; changing the environment of an attach client does not change an already-started container. The source deployment helper inherits that container environment for Debug and Release. For a worker, a Debug launch can set `env.OAK_EDGE_ALGORITHM` in its local generated workspace; source Release uses the `netmanager` systemd service's environment. Use a local systemd drop-in for persistent configuration, rather than editing the published unit.

These are process-wide selectors. Per-service names, weights, resource measurements and policy delivery require the later wire/data-model work. Selecting `halo` now fails because no HALO implementation is registered. The defaults work without any added environment setting.

### Verify and debug a class

Use the real `root_service_manager`, `cluster_service_manager` and `NetManager` Debug/Release profiles in the [development manual](../debug-guide/README.md#12-debug-an-algorithm-class-and-check-a-reboot). Application traffic comes from the real load-generator server. Place breakpoints in the existing routing callbacks, `balancing.Select` and the selected class; no synthetic payload or candidate list is supplied.

Root/cluster callbacks process actual route queries, while NetManager chooses a destination for a new flow. Existing flow/route caches can avoid those calls for subsequent traffic. A request must follow the application's service-VIP/overlay path to exercise selection; a direct request to an instance or the root API does not prove that this balancer ran. The framework still does not implement HALO weights.

The core repository's [existing placement-class contract](https://github.com/ECTLab/oakestra-load-balancing-project/blob/lb_develop/load-balancing-docs/readme.md#existing-algorithm-class-standard) remains separate from traffic distribution.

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
