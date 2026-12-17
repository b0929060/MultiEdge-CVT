# Stage 5.3b — Runtime optimization nested ablation

This is an experiment runner, not a change to tracking, sharing, adaptive policy,
edge implementation, or Dashboard. Requires the pushed Stage 5.3a files and
the completed reference manifest from the reported Stage 5.3a experiment.
The reference is pinned to SHA-256
`dfc0350b5772a78976c996150c3b2bb65477e7e9934cdfb09fcabb19a177a038`.
It validates identical model, video, GT, fixed opportunity, timestamp bytes,
pre-existing tracked source and edge image IDs. If an image or source changes,
stop and investigate rather than rebuilding or editing the reference.

## Design

All cases use D2 (Active camera selection, Predictive cache-aware v2), S02
145–195 s, official offsets, target c006+c009, interval 10, history 5, TTL 15,
threshold 0.4, imgsz 640, conf 0.25, benchmark ON, web preview OFF, normal
network (noqueue, no bandwidth override); same 21 fixed GT opportunities.
RPC keep-alive and diagnostics OFF. No profiling.

| Case | OpenVINO | Source reuse | Resource cache |
|---|---|---|---|
| P0 | auto | OFF | OFF |
| P1 | auto | ON | OFF |
| P2 | auto | ON | ON |
| P3 | t2 (2 threads, 1 stream) | ON | ON |

Nested marginal effects: P0→P1 source embedding reuse; P1→P2 source resource
snapshot cache conditional on source reuse; P2→P3 OpenVINO T2 with both
caches enabled; P0→P3 cumulative runtime changes. Resource cache is scoped
to reuse groups; an independent cache-only comparison is not meaningful.
P0 is not broadcast/fixed: D2 stays unchanged.

Four Williams-design blocks, 16 runs in total. Every case occupies each
block position once, and each ordered within-block adjacent pair occurs once.

1. P0, P1, P3, P2
2. P2, P3, P1, P0
3. P3, P0, P2, P1
4. P1, P2, P0, P3

All three containers recreated without a build before every run. Capture
effective properties, cgroup, CPU affinity, image ID, model hash; warm five
extra Re-ID calls per camera plus existing tracking preflight. Require
consistent settings within profiles, same image, precision, execution mode,
device, CPU quota and affinity as Stage 5.3a. T2 must match prior compiled
settings exactly; auto may choose its own thread/stream configuration.
This excludes container startup and warmup from adapter wall time.
Do not run concurrent Dashboard, tracker or benchmark jobs.

## PowerShell (repository root with edge Conda environment active)

Stop running Dashboard server (Ctrl+C in its terminal) and other experiments.
Keep Docker running with current integrated images. Do **not** build new
images. Resolve existing manifest:

```powershell
$refHash = "dfc0350b5772a78976c996150c3b2bb65477e7e9934cdfb09fcabb19a177a038"
$reference = Get-ChildItem results/performance_profiling -Filter matrix.json -File -Recurse |
    Where-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash -eq $refHash } |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $reference) { throw "Original Stage 5.3a reference manifest not found" }

python scripts/smoke_test_runtime_ablation.py
if ($LASTEXITCODE -ne 0) { throw "Smoke test failed" }
python scripts/run_runtime_ablation.py --preflight-only --reference "$reference"
if ($LASTEXITCODE -ne 0) { throw "Reference/input preflight failed" }

git add scripts/run_runtime_ablation.py scripts/smoke_test_runtime_ablation.py docs/runtime_ablation.md
git diff --cached --check
git status --short

$compose = @("-f","docker-compose.yml","-f","docker-compose.netem.yml","-f","docker-compose.monitor.yml","-f","docker-compose.reid.yml")
docker compose @compose ps
python scripts/network_emulation.py show
# All three root qdisc must be noqueue. If deliberately clearing a previous
# test's settings, use python scripts/network_emulation.py clear, then show again.

$stamp = Get-Date -Format yyyyMMdd_HHmmss
$matrixB = "results/performance_profiling/stage53b_runtime_$stamp"
$analysisB = "results/performance_profiling/stage53b_analysis_$stamp"
python scripts/run_runtime_ablation.py --reference "$reference" --matrix "$matrixB" --output "$analysisB"
if ($LASTEXITCODE -ne 0) { throw "Runtime ablation failed or comparison gates failed; inspect outputs, do not retry blindly" }
```

On failure, inspect `$matrixB/matrix.json` (`active_attempt`, `failure`) and
partial logs. The script never overwrites or automatically retries.
If all runs finish but a comparability gate is false, the compiler writes all
analysis files and exits 2. Preserve and inspect them rather than cherry-pick.
If all runs finish and analysis needs to be repeated, use the same source
fingerprint and a new output directory with `--analyze-only`:

```powershell
$analysisRetry = "results/performance_profiling/stage53b_reanalysis_$(Get-Date -Format yyyyMMdd_HHmmss)"
python scripts/run_runtime_ablation.py --analyze-only --reference "$reference" --matrix "$matrixB" --output "$analysisRetry"
```

On success the last containers are P3; host environment variables are restored
to their pre-run values whether successful or failed. This is not equivalent
to turning Dashboard host source reuse on; set the host variable explicitly
when launching future Dashboard demonstrations. On failure the containers
remain in the last attempted configuration for diagnosis. Do not use other
experiments on that deployment until the configuration is verified.

## Output and interpretation

Share the five analysis files and the manifest:
- runtime_ablation_summary.json
- runtime_ablation_runs.csv
- runtime_ablation_aggregate.csv
- runtime_ablation_pairs.csv
- runtime_ablation_pair_summary.csv
- matrix.json (in matrix directory)

Validate raw predictive decisions and per-target ACK records, route accounting,
source reuse and resource cache logs, exact processed frame keys, fixed GT and
saved configuration. Report strict comparability on frame/track/workload,
dispatch schedule/outcomes, HTTP body bytes, policy; preserve all outcomes
even if a gate fails. A GT recovery loss is an outcome and not excluded.
Pairwise reduction is (before-after)/before, positive means lower cost.
For accuracy-like recovery fractions or FPS use signed absolute deltas.
Resource cache effect is measured actual fetches/hits, not candidate count.
The expected D2 workload from 5.3a was 250 handoffs, 130 sharing groups,
917 target Re-ID calls; expected OFF/ON source Re-ID roughly 250/130 if
all events are accepted FLOAT32, **not** hardcoded results. Cache TTL/freshness
may vary. Auto vs T2 is a compile-profile comparison under the same CPU quota,
not a claim that allocating two physical CPU cores doubled CPU resources.
Wall time excludes startup/warmup; body bytes exclude headers and host relay.
Repeated runs on one development segment do not demonstrate generalization,
statistical independence, or full MTMC IDF1.

## Validation

`smoke_test_runtime_ablation.py` uses a synthetic backend and checks balanced
order, reference digest, image mismatch, per-run recreation, paired aggregation,
loss preservation, drift, and failure/environment cleanup. It does not execute
actual Docker, OpenVINO, CUDA, or raw CityFlow logs. The physical workload and
all raw logs are verified during the user's real matrix.
