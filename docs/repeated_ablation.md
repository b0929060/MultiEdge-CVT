# Stage 5.3a — Repeated ablation (normal network)

## Research question and scope

Is the reduction in source sharing work reproducible on the established S02
workload when camera selection and predictive scheduling are varied independently?
This stage repeats the four integrated conditions without Dashboard, preview,
host/Edge profiling, RPC diagnostics, or changes to the runtime policies.

This is **a repeated experiment on the previously used development interval**,
not an independent holdout/generalization experiment. The existing scenario is
S02 with c007 as source and c006/c009 as receivers. The model is fitted on
[0,130), followed by a required 15-second separation; the current evaluation
window is [145,195), which has already been inspected repeatedly. The shortest
source recording ends around 196.56 seconds on the official timeline. There is
no useful additional disjoint interval under the current frozen model/scope.
Do not silently shorten the guard or retrain on overlapping data to claim a
holdout. Independent evaluation would require an additional recording/topology
or a separately designed and frozen evaluation protocol.

## Frozen cases

| Case | Camera selection | Handoff schedule | Source reuse | Resource cache | OpenVINO |
|---|---|---|---|---|---|
| A | Broadcast | Fixed | ON | ON | t2 |
| B | Active | Fixed | ON | ON | t2 |
| C2 | Broadcast | Predictive v2 | ON | ON | t2 |
| D2 | Active | Predictive v2 | ON | ON | t2 |

A is an **already optimized control**, not the original unoptimized baseline.
A→B isolates selection under fixed scheduling, A→C2 isolates predictive
scheduling under broadcast, B→D2 and C2→D2 isolate the respective factor when the
other factor is enabled, A→D2 is their combined effect. Interactions may exist.

Four blocks (16 independent executions of the same video, not 16 independent
dataset samples) are scheduled in a counterbalanced Williams design:

| Block | Position 1 | Position 2 | Position 3 | Position 4 |
|---|---|---|---|---|
| 1 | A | B | D2 | C2 |
| 2 | B | C2 | A | D2 |
| 3 | C2 | D2 | B | A |
| 4 | D2 | A | C2 | B |

Every case occurs once per position and each ordered within-block adjacent
pair occurs once. Blocks mitigate order effects but do not establish statistical
significance, eliminate all thermal/load drift, or prove generalization.
Each execution has the same extra warmups, fresh host tracker process, and
standard preflight/reset. Same video, official offsets, model, fixed GT set,
threshold, interval, resolution, containers and compiled settings. No network
restriction, no configured bandwidth hint. Unknown bandwidth may trigger the
conservative Float32 path.

## Install and execute (Windows PowerShell)

Stop Dashboard and all other tracking jobs. Extract the ZIP to the repository
root on `integration/predictive-performance`. There are only three new files;
no source replacement, Dockerfile edit, model change, or image rebuild.

```powershell
git branch --show-current
git status --short
python scripts/smoke_test_repeated_ablation.py
python scripts/run_repeated_ablation.py --preflight-only
```

The smoke test uses a synthetic backend: orchestration, input hashing, balanced
order, aggregation, lost GT outcomes, failure preservation and environment
restore. It does not exercise real GPU, OpenVINO, Docker, or actual CityFlow.
The live runner delegates raw-log/GT/cache/dispatch validation to the already
tested Stage 5.2e `run_integrated_validation.examine` implementation. The
offline preflight hashes all three videos, GT files, camera model, fixed set,
timestamps, detector and Re-ID weights. Missing or differing inputs must be
investigated before running; do not edit the fixed GT file to pass.

```powershell
git add scripts/run_repeated_ablation.py scripts/smoke_test_repeated_ablation.py docs/repeated_ablation.md
git -c core.whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol --no-pager diff --cached --check

$env:MULTIEDGE_OV_PROFILE = "t2"
$env:MULTIEDGE_SOURCE_REUSE = "1"
$env:MULTIEDGE_RESOURCE_CACHE = "1"
$env:MULTIEDGE_RPC_KEEPALIVE = "0"
$env:MULTIEDGE_RPC_DIAGNOSTICS = "0"
$compose = @("-f","docker-compose.yml","-f","docker-compose.netem.yml","-f","docker-compose.monitor.yml","-f","docker-compose.reid.yml")
docker compose @compose ps
python scripts/network_emulation.py show
```

Expect three healthy containers and root qdisc noqueue for each. If project
netem restrictions remain, use `python scripts/network_emulation.py clear`
only in the dedicated idle experiment setup; the runner itself refuses
non-noqueue state rather than modifying it. If container environment is wrong,
recreate once with the settings above before the matrix; do not recreate a
container mid-matrix. Host variables are restored by the runner.

```powershell
$matrix = "results/performance_profiling/stage53a_repeated_$(Get-Date -Format yyyyMMdd_HHmmss)"
$output = "${matrix}_analysis"
python scripts/run_repeated_ablation.py --matrix "$matrix" --output "$output"
```

Allow roughly 25–40 minutes based on previous runtimes, not a time guarantee.
Every completed run is audited and recorded before moving on. No automatic
retry: a failed/ambiguous run leaves its failure details and completed entries
in `matrix.json`. Do not reuse that directory or silently replace a case.
Do not open the Dashboard, run another tracking process, modify files/settings,
or rebuild containers while this matrix is running.

## Outputs and interpretation

Return:
- matrix directory: `matrix.json` (plan, input hashes, host software, source
  fingerprint, compiled runtime/container metadata, attempted and completed runs);
- analysis directory: `repeated_ablation_summary.json`,
  `repeated_ablation_runs.csv`, `repeated_ablation_aggregate.csv`,
  `repeated_ablation_pairs.csv`, `repeated_ablation_pair_summary.csv`.

All per-run raw files remain under `results/adaptive_tracking`. Each contains
the run-associated `integration_config.json`, including pre/post qdisc readback.

Run summaries include source and target Re-ID work, sharing groups/attempts,
transmissions, accepted and mode counts, source/resource cache accounting,
HTTP body bytes, matching counts, adapter wall/FPS, host RPC/peer RTT
means and P95 (per run), and fixed-GT first/any recovery lower bounds.
The report shows n, mean, sample SD, median, min and max; per-block paired
differences and identity losses/gains are preserved. Latency statistics are
per-run summaries, not pooled request quantiles or deadline success.
The fixed GT identity opportunity set includes undetected targets and is not
full MTMC IDF1/HOTA. Handoff HTTP body bytes are not full wire utilization.
Wrong and unknown first assignments are separate.

Strict comparability requires identical tracking hash, frame keys, target
workload, same predictive policy, and all accepted Float32 under the normal
network conditions. A failure weakens interpretation and exits 2 **after saving
the report**; data is not discarded. GT recovery loss is separately reported;
it does not make a run invalid. No-loss is descriptive and not a significance
test. Exit 1/traceback indicates a structural/audit/execution error.

For a completed matrix, offline recomputation is allowed with an unused output
directory and identical input/source fingerprints:

```powershell
python scripts/run_repeated_ablation.py --matrix "$matrix" --output "${output}_reanalysis" --analyze-only
```

Do not include results, dataset videos or model weights in the Git commit.
No formal network-pressure or unoptimized-runtime claims yet. These are
separate later stages, with algorithms and controls frozen before collection.
