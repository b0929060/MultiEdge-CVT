# Stage 5.2e — Predictive / Performance integration

## Scope

Merge `81fbb9f` (performance) and `746122d` (predictive) on
`integration/predictive-performance`; common ancestor `c5e3d20`.
Both original feature branches remain unchanged. Keep the existing merge in progress
until local checks pass. The temporary guarded resolution tool is not committed.

The supplied three-way source archive has two textual conflicts in
`src/tracking_integration.py`. Preserve both initialization blocks and both summary
metadata sets, validate source reuse accounting before updating predictive ACK,
and check that the actual dispatch matches the scheduled frame, local ID, time
and target list before transmission. An incomplete gate fails closed. No replay,
async execution, change of predictive policy/threshold, or new cache is introduced.
The predictive analysis now validates actual source calls and hits independently,
checks group scope and prior accepted donor, and compares reuse configuration.
Legacy OFF logs retain support; paired cases must have the same reuse setting.

## Local validation

Resolve using the supplied temporary script (dry-run then `--apply`). Stage the
three resolved/updated files and these three new files:

- `scripts/run_integrated_validation.py`
- `scripts/smoke_test_predictive_performance_integration.py`
- `docs/predictive_performance_integration.md`

The synthetic regression uses actual Host adapter, AdaptiveRuntime/API and both
reuse mechanisms with simulated workers, monitor data and peer delivery. It also
runs the four-case orchestration against synthetic tracking/GT data. It does not
validate GPU inference, real Docker, real CityFlowV2 or real network stress.
Run legacy tests with `MULTIEDGE_SOURCE_REUSE=0`, `MULTIEDGE_RESOURCE_CACHE=0`,
`MULTIEDGE_RPC_KEEPALIVE=0`, `MULTIEDGE_RPC_DIAGNOSTICS=0`, `MULTIEDGE_OV_PROFILE=auto`.
The joint smoke overrides source reuse and resource cache internally and restores
its environment. No container-side new source needs a Docker COPY change.

## Four-case development acceptance (normal network, no profiling)

Set T2, source reuse ON, resource cache ON, RPC keep-alive/diagnostics OFF. Build
and recreate containers once. Stop Dashboard and other tracking jobs. Stage all
resolved code before running. The runner clears netem, checks actual container
environment, warms up each case, records compiled configuration before/after,
and uses new-run directory association. Same containers used for every case;
preflight resets receiver registry. The runner refuses unexpected container or
tracked-source changes, wrong model/GT hashes, and ambiguous run directories.

| Case | Camera selection | Schedule | Policy |
|---|---|---|---|
| A | broadcast | fixed | default v1 (inactive) |
| B | active | fixed | default v1 (inactive) |
| C2 | broadcast | predictive | v2 |
| D2 | active | predictive | v2 |

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
$matrix = "results/performance_profiling/stage52e_matrix_$(Get-Date -Format yyyyMMdd_HHmmss)"
$comparison = "${matrix}_analysis"
python scripts/run_integrated_validation.py --matrix "$matrix" --output "$comparison" --fixed "$fixed" --model "$model"
```

The analysis independently audits raw dispatch, ACK, selection, source reuse,
resource cache, and fixed GT results. It outputs `integration_summary.json` and
`integration_overview.csv`. Exit 2 means at least one comparability or verified
recovery no-loss gate failed; reports still exist. Exit 1/traceback means an
invalid or incomplete run/audit. Do not silently relax gates or merge to main.
With `--analyze-only` the same command re-analyzes a completed matrix using a new
output directory without invoking Docker or tracking. The runner restores Host
environment values, leaves containers and netem in their explicitly configured
normal-network state, and never automatically retries a failed run.

Do not expect cross-case exact match-event parity: predictive scheduling changes
source events. Same frame keys/tracking bytes/target workload are comparability
checks, and verified identity sets are compared (lost/gained/retained) separately.
The all-pairs no-loss gate is a conservative development acceptance criterion,
not a statistical significance test. A is an optimized control, not the original
unoptimized system. 145–195 s is the already-used development interval; no claim
of holdout generalization, full MTMC accuracy, or final latency improvement.
Dashboard predictive controls are deferred to the next integration step. Mixed
mode and network pressure require separate integrated validation later.
