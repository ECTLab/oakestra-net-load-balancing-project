# Reference-algorithm verification — 9 December 2026

These checks apply to the revisions below. For the current class contracts and
the C3 settings used by the standalone HTTP comparison, see the
[class and integration guide](reference-algorithms.md#c3).

## Source protection

| Item | Revision / result |
| --- | --- |
| Net before this addition | `c58f6afa3ad99814efe9d79bc35cbf4513ffef85` |
| Added class commit | `748475b088012ed9196f1e5578910242983ef411` |
| Core protected revision | `7c850a37bc0b7684e0ef7557e88fd542ae87bec5` |
| Existing application files modified, deleted or renamed by the reference-class work | **0** in both repositories |
| New source files | **7** in Net; **0** in Core |
| New documentation | This record and `reference-algorithms.md` |
| Existing factories/defaults | Unchanged; HALO remains active |
| Reference-class activations in the running lab | **0**; native checks use private source copies |

The class commit contains only additions: six Go files in
`node-net-manager/balancing` and `algorithms/l3.py` in the cluster service manager.
That class commit changes no module dependency, database, wire DTO, route, port
or debug helper. Later debugger fixes have their own commits and verification
in the [development manual](../debug-guide/README.md#12-verification-scope-changed-files-and-recovery).
Tests, source clones and generated fixtures are outside both application repos.

## Executed checks

| Check | Result |
| --- | --- |
| New L3 Python tests | **39 passed**: paper equations, EWMA half-lives, idle/failed windows, malformed/replayed input, atomic updates, grouping, timer restart and callback failure |
| Existing cluster HALO Python regression tests | **84 passed** |
| Existing root HALO Python regression tests | **24 passed** |
| Linux Go selected-package run | **212 named case entries passed**, including **20 new reference-algorithm cases** and retained existing tests |
| Linux full build and `go vet ./...` | Passed in Net `node-net-manager` and Core `go_node_engine` |
| Go race detector | Passed in both modules' `balancing` packages |
| Smooth WRR source oracle | **125** integer-weight configurations, **100** choices each, matched the compiled, unchanged NGINX selection function |
| C3 source oracle | **12** score cases and **8** rate-control cases matched execution of the authors' actual Python methods |
| Concurrent LC admission | **300** connecting reservations split equally over three initially equal replicas; releases and copied-handle protection passed |
| C3 lifecycle/error checks | Cancellation, outstanding work, malformed feedback, duplicate/copied/foreign handles, bad/panicking callbacks, and simultaneous independent groups passed |
| L3 sampler | Boundary draws, complete-snapshot validation, expiry, no HALO mixing and **100,000** concurrent weighted-random choices passed |
| Real TCP/RPC on Linux | TCP half-close retained its lease; full closure released it. Concurrent C3 RPCs used three instrumented HTTP servers with measured processing time and waiting-queue feedback |

The Linux checks ran in a separate source copy using cached tools/dependencies.
They did not replace running source trees, activate policies, or restart services.

## Actual L3 measurement/serialization check

Two private HTTP endpoints supplied **1,849** and **986** successful requests
over an actual **10.0047-second** collection window. Measured successful-RPC P99
values were **0.008072 s** and **0.013516 s**. These are test-fixture observations,
not comparative algorithm results.

The cluster class's default timer published twice, **5.00013 seconds** apart.
Its serialized `WorkerUpdate` was then read and accepted by the new Go L3
sampler using the existing `Update` structure. This verifies the calculation,
class-owned timer and Python-to-Go payload boundary in the isolated test.
The existing production MQTT/factory path was not switched to L3.

## Reference versions and reproduction

- NGINX `release-1.28.0`, `ngx_http_upstream_round_robin.c`:
  SHA-256 `1206f6f1aca5303c381808b6a2616399e4c719b69024851a28ec4d61246baad9`.
- NGINX `ngx_http_upstream_least_conn_module.c`:
  SHA-256 `c2d7127a228575ad9b8e3e8c2fe0ad72fa8144234068f9edc95b2e75b50411e0`.
- C3 authors' `absim`: commit
  `348dac6afbc06532dda2d9da31808cfec5746d63`.
- L3 authors' implementation: commit
  `ea5e3ea2e559705fbed33b0ed921323fd3732062`.
- Original papers, exact links, formula locations and paper/source differences
  are listed in [the guide](reference-algorithms.md#primary-references).

Retained evidence is beside the dissertation under
`04-Related-Work/algorithm-verification`: `references` contains pinned sources;
`tests` contains `build_oracles.py`, the extracted private NGINX C oracle,
`reference_algorithms_test.go`, `test_l3.py`, `live_l3_metrics.py`, `run_linux.py`,
source hashes and execution logs. `run_linux.py` reads the existing private lab
inventory/password transport; no lab address or password is embedded in these
repository documents. It builds a private copy, uses the cached toolchain and
runs the retained Go cases. Run the Python cases separately with the cluster
service-manager directory on `PYTHONPATH`. None of those tests needs to be copied
into the production repository.

The source oracles verify WRR's recurrence and C3's score/rate equations. L3 is
checked against paper equations rather than silently accepting the repository's
different variant. These checks do not prove general convergence, failure
recovery or lower tail latency. Production LC/C3 lifecycle adapters and an
actual L3 RPC observer are still required, as explicitly described in the guide.

## Readability and native-debugger recheck

The class clarification commit `a440659` adds source/paper links and method
comments to the same seven added files. L3's positional weight call is written
with explicit parameter names. The equations, factories and production
activation status stay the same; no existing HALO/Core application file is edited.

The repeated run passed 39 Python L3 cases, both modules' full build/vet,
their selected Go cases and both balancing race checks. The real HTTP window
contained 2,010 and 1,033 successful RPCs over 10.0031 seconds, with P99
observations 0.007475 and 0.012972 seconds. Its timer publications were
5.00020 seconds apart. These are new fixture observations, not a latency ranking.

Actual Delve/debugpy sessions stopped inside RR, WRR, LC, C3, the Go L3 sampler
and the Python L3 controller. They inspected values and stepped before letting
the retained cases finish successfully. The optional generated private workspace
was then exercised using all 12 profiles' build/DAP settings: six Debug cases
hit class breakpoints, and six Release cases finished without breakpoints.
Tests, generated workspaces and their equation driver stay outside the code repos.

The retained `tests/class_workspace.py` creates that workspace after the source
runner finishes. It is for reviewing inactive classes; the real project keeps
HALO selected. Actual HALO telemetry, control updates and source-specific WRR
were checked separately with live traffic in the debugger audit.

## 11 December follow-up

The follow-up reran the retained source oracles on the current Net classes,
the 39 L3 Python tests, the HALO regression suite and the Go race checks.
The real L3 HTTP fixture produced a policy on its five-second timer. The worker
accepted the same serialized rows with their original lease length. The runner
refreshes the fixture timestamp for the wire-format test so compilation time
does not consume the lease. Independent tests exercise expired policies.

The newly reproduced cases cover one worker binding across MQTT and selection,
C3's default two-interval hysteresis, rejection of retired L3 producers, and
separation of L3 weights from HALO weights and probe targets. RR and WRR also
passed through the normal route resolver with existing flows pinned.
The full procedure and logs are in `Oakestra/Debug Lab/Code Audit`, outside both
application repositories.
