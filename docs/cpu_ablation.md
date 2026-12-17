# Stage 5.3d — Source CPU quota / adaptive JPEG offload eligibility

## Purpose and design

Stage 5.3c shows that restricted (2 Mbps) configured bandwidth can induce
Int8 and reduce handoff JSON body bytes, whereas the 30 Mbps cases were
Float32. This experiment investigates the compute-resource side of the
existing adaptive policy, without editing the policy or forcing a mode.

| Case | c007 CPU cores | c006/c009 CPU cores each | c007 egress | Policy bandwidth |
|---|---:|---:|---:|---|
| C1_U | 1 | 1 | 30 Mbps | unknown |
| C1_A | 1 | 1 | 30 Mbps | 30 Mbps |
| C05_U | 0.5 | 1 | 30 Mbps | unknown |
| C05_A | 0.5 | 1 | 30 Mbps | 30 Mbps |
| C025_U | 0.25 | 1 | 30 Mbps | unknown |
| C025_A | 0.25 | 1 | 30 Mbps | 30 Mbps |

All c007 egress profiles use zero added delay and loss. Receiver egress is
unshaped. All containers keep their 512 MiB budget. Active camera selection,
Predictive cache-aware v2 (D2), T2 (2 threads, 1 stream), source reuse enabled,
resource cache disabled for **both** U and A, HTTP keep-alive/diagnostics off.
The original S02 145–195 s development clip, model, GT, offsets, 1502 frames,
21 fixed opportunities are unchanged. Benchmark on, preview/profiling off.

Two mirrored blocks (12 runs):
- C1_U, C1_A, C05_A, C05_U, C025_U, C025_A
- C025_A, C025_U, C05_U, C05_A, C1_A, C1_U

U does not force Float32: it withholds configured bandwidth. A provides the
30 Mbps configured cap, not measured capacity. U→A within a quota assesses
bandwidth-aware offload eligibility under matched physical conditions.
Quota changes at fixed awareness assess the effect of resource constraint.
The policy may send JPEG if source is overloaded (e.g. source process CPU
at least 80% of its assigned CPU capacity, or queue depth at least 3,
with hysteresis), bandwidth sufficient and receiver resource/health
conditions met. See the recorded thresholds for the exact decision.
The actual modes and GT recovery are outcomes. JPEG might not occur
because the tracking workload is sequential and the policy samples periodically;
that is a valid result, not grounds to change thresholds or retry. If no JPEG
occurs, no live offload benefit has been demonstrated by this experiment.

## Implementation and verification

- Requires the completed Stage 5.3c matrix (SHA-256
  `b617c88d3b478454c0293d0c41ec7bacb3cf88226f6e12880053ab841799e513`).
  Checks the reference's run order, qdisc evidence, original model/data bytes,
  previous source fingerprint, actual policy hash, and compiled P3 baseline.
- Fresh containers with the existing images, no rebuild. A generated
  `cpu_override.json` (Compose file) in the matrix directory changes only
  `services.edge-c007.cpus`. No tracked Compose file changes. Applying the
  quota at container **creation** lets the resource monitor read its proper
  quota at startup. Do not use docker update: its monitor capacity may be stale.
- Before tracking, verify compiled cgroup cpu.max and unchanged period,
  T2 effective properties, image, Re-ID hash, affinity and other properties.
  Verify live /resources process CPU capacity and container CPU limit plus
  both 512 MiB memory budgets. Receiver caps must remain one core. The
  program stops if an effective OpenVINO setting differs from the reference.
- Snapshot /resources and cgroup v2 cpu.stat before/after each tracking
  subprocess; track monotonic deltas usage_usec, nr_periods, nr_throttled,
  throttled_usec for each node. These include the full surrounding container
  workload (preflight, tracking, subprocess stop, short collection overhead),
  not solely adapter timing. The fractional throttled periods are descriptive;
  throttled_usec is a kernel counter, not elapsed video time.
- Decision metrics report fresh source CPU observations (relative to quota),
  maximum/mean and count at the entry threshold, high queue observations,
  and source/receiver/link freshness misses. Values are per-handoff samples
  and can repeat; they are not a regular time series. All policy log decisions
  are replayed using recorded metrics, thresholds and preceding accepted
  modes. JPEG receiver extraction is counted separately from regular target
  match Re-ID. For unconfirmed delivery the total including JPEG is unknown.
- Actual run audit uses identical original fixed GT opportunities. Only the
  copied bandwidth comparison parameter changes in A. GT losses and changes
  in mode and routes are retained. Pair comparison includes common accepted
  routes and their actual body bytes. No claims of full MTMC accuracy, full
  wire bytes, physical throughput, or independent holdout performance.

## Run instructions (PowerShell, edge environment, repository root)

Stop Dashboard and other tracking jobs first. Keep Docker running. Do not
rebuild images while using the pinned reference. Extract the three new files.

```powershell
git status
git branch --show-current
python scripts/smoke_test_cpu_ablation.py
if ($LASTEXITCODE -ne 0) { throw "CPU ablation smoke failed" }

git add scripts/run_cpu_ablation.py scripts/smoke_test_cpu_ablation.py docs/cpu_ablation.md
git diff --cached --check
if ($LASTEXITCODE -ne 0) { throw "Diff check failed" }

$refHash = "b617c88d3b478454c0293d0c41ec7bacb3cf88226f6e12880053ab841799e513"
$referenceD = Get-ChildItem results/performance_profiling -Filter matrix.json -Recurse -File |
    Where-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash -eq $refHash } |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $referenceD) { throw "Stage 5.3c reference matrix not found" }

python scripts/run_cpu_ablation.py --reference "$referenceD" --preflight-only
if ($LASTEXITCODE -ne 0) { throw "CPU ablation preflight failed" }

$compose = @("-f","docker-compose.yml","-f","docker-compose.netem.yml","-f","docker-compose.monitor.yml","-f","docker-compose.reid.yml")
docker compose @compose ps
python scripts/network_emulation.py show
# All must be qdisc noqueue before starting.

$stamp = Get-Date -Format yyyyMMdd_HHmmss
$matrixD = "results/performance_profiling/stage53d_cpu_$stamp"
$analysisD = "results/performance_profiling/stage53d_analysis_$stamp"
python scripts/run_cpu_ablation.py --reference "$referenceD" --matrix "$matrixD" --output "$analysisD"
if ($LASTEXITCODE -ne 0) { throw "CPU ablation or comparability failed; inspect retained results" }
```

Success restores base Compose P3 (all one core, T2, resource cache ON,
noqueue) and the original host environment. Source reuse is host-side; if
it was not set beforehand it will remain unset afterward, as in Stage 5.3c.
The runner verifies final effective quota and monitor limits. On failure
it attempts to clear its own c007 qdisc and preserves containers and matrix
failure evidence. A fractional CPU quota may remain active: do not start
other experiments. Report the failure first; only after evidence is saved
restore base Compose without the generated override and with P3 env.
No automatic retries, no destructive container cleanup, no automatic push.

Use --analyze-only with the same reference and completed matrix and a fresh
output directory if re-analysis is needed; no Docker calls. Do not overwrite
existing output folders. If strict workload comparability fails, the report
is still saved and the program returns exit code 2.

## Outputs

- matrix.json (matrix directory): planned/actual case order, exact reference,
  run identifiers, before/after CPU and resource evidence, compiled reports,
  netem evidence, failure and restoration status.
- cpu_ablation_summary.json: aggregate and paired metrics, gate checks,
  mode counts/reasons, per-target accounting, per-run CPU evidence, GT
  opportunities and identity losses.
- cpu_ablation_runs.csv
- cpu_ablation_aggregate.csv
- cpu_ablation_pairs.csv
- cpu_ablation_pair_summary.csv
- cpu_ablation_common_routes.csv

The smoke test simulates orchestration/quotas/metrics and exercises the real
pure sharing-policy decision function. It does not run Docker or CityFlow
on the workstation. Real runtime compatibility and actual mode selection
must be verified by the matrix.
