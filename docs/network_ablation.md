# Stage 5.3c — Configured-bandwidth awareness under egress netem

## Question
With the same D2 policy (Active camera selection and Predictive cache-aware v2),
does supplying the configured source egress rate to the existing adaptive
sharing policy change representation cost, observed latency, or GT recovery?
We do not implement a bandwidth estimator or force a representation mode.
The U control is the identical adaptive policy with bandwidth unknown. On a
healthy ready system U normally chooses Float32. A uses the configured cap,
not measured available bandwidth. Both see the exact same physical shaping.
The source c007 eth0 is the only shaped interface; receiver egress is unshaped.
The configured delay is one-way additional c007 egress latency, not measured
RTT and not symmetric link delay. All loss settings are zero. TCP/HTTP,
health probes, ACKs and other source egress traffic also traverse that qdisc.
Actual throughput is not measured here.

| Case | c007 egress cap (Mbps) | added c007 egress delay (ms) | bandwidth provided to policy |
|---|---:|---:|---|
| H_U | 30 | 0 | unknown |
| H_A | 30 | 0 | 30 |
| L_U | 2 | 0 | unknown |
| L_A | 2 | 0 | 2 |
| LD_U | 2 | 20 | unknown |
| LD_A | 2 | 20 | 2 |

The main causal comparison within each physical profile is U→A.
H→L changes the cap at zero added delay; L→LD adds 20 ms at fixed 2 Mbps.
These contrasts are descriptive repeated executions of the same S02
development clip, not independent clips or a statistical significance test.
The two ordered blocks comprise 12 tracking jobs:
- H_U, H_A, L_A, L_U, LD_U, LD_A
- LD_A, LD_U, L_U, L_A, H_A, H_U

Every job freshly recreates the same three edge images without rebuild,
verifies T2 effective properties, CPU resources, policy config and model,
warms the models, sets netem, waits for peer sampling, probes c006/c009
three times, records before/after qdisc and uses the same D2 tracking args.
Fixed S02 145–195 s, 1502 frames expected, 21 fixed GT opportunities,
official offsets, target both, benchmark ON, preview/profiling OFF.
Source reuse ON, T2 ON; resource cache OFF in both U and A because explicitly
configured bandwidth makes this cache ineligible. RPC keep-alive/diagnostics OFF.
Comparison against the earlier P3 wall time is not a direct controlled
comparison (resource cache is intentionally off here).

Expected healthy behavior (not hardcoded): U Float32; A at 2 Mbps Int8,
A at 30 Mbps usually Float32. JPEG requires sufficiently high bandwidth,
healthy receiver budget and source overload/unavailability; DEFER requires
unhealthy/unknown peer or no safe representation. There is no requirement
they appear in this healthy zero-loss matrix. Existing pure policy smoke
tests exercise all four modes using deterministic inputs, not physical
throughput or accuracy results. No forced outage; ambiguous HTTP errors are
not blindly retried.

## Source/data checks

Requires the actual completed Stage 5.3b matrix.json, pinned SHA-256
`86c650ded101e430891a4115ae5a95b6ae41452f24abf10a55389d1acc4038a4`.
The previous summary is not a substitute for the manifest. The runner checks
same original input bytes and pre-existing source fingerprint; actual T2
compiled config/image/CPU quota/affinity as the reference; policy JSON agrees
between host and containers and is hashed in this matrix. Stage 5.3b used
resource cache ON for P3, but this matrix intentionally sets OFF.
The existing fixed GT evaluator requires its recorded bandwidth to match
the run. A deep copy of the original fixed set changes only the bandwidth
parameter for the current condition; GT opportunities, model hash, coordinates,
time window and all other parameters are unchanged. No original file is edited.

## PowerShell (edge Conda environment, repository root)

Stop the Dashboard server and all other experiments. Keep Docker running.
Do not build new images or use concurrently running Dashboard/netem commands.
Extract the archive into the repository root without overriding existing files.

```powershell
git status
git branch --show-current
python scripts/smoke_test_network_ablation.py
if ($LASTEXITCODE -ne 0) { throw "Network smoke failed" }

$refHash = "86c650ded101e430891a4115ae5a95b6ae41452f24abf10a55389d1acc4038a4"
$referenceC = Get-ChildItem results/performance_profiling -Filter matrix.json -Recurse -File |
    Where-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash -eq $refHash } |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $referenceC) { throw "Stage 5.3b reference manifest not found" }

python scripts/run_network_ablation.py --preflight-only --reference "$referenceC"
if ($LASTEXITCODE -ne 0) { throw "Preflight failed" }

git add scripts/run_network_ablation.py scripts/smoke_test_network_ablation.py docs/network_ablation.md
git diff --cached --check
git status --short

$compose = @("-f","docker-compose.yml","-f","docker-compose.netem.yml","-f","docker-compose.monitor.yml","-f","docker-compose.reid.yml")
docker compose @compose ps
python scripts/network_emulation.py show
# All three should be qdisc noqueue. If intentionally removing a project
# netem from earlier, use python scripts/network_emulation.py clear then show.
# Never replace third-party qdisc.

$stamp = Get-Date -Format yyyyMMdd_HHmmss
$matrixC = "results/performance_profiling/stage53c_network_$stamp"
$analysisC = "results/performance_profiling/stage53c_analysis_$stamp"

python scripts/run_network_ablation.py --reference "$referenceC" --matrix "$matrixC" --output "$analysisC"
if ($LASTEXITCODE -ne 0) { throw "Network ablation or comparability failed; inspect manifest/outputs, do not retry blindly" }
```

Successful completion explicitly clears c007 netem after every run and restores
Stage 5.3b P3 deployment (T2, resource cache ON, noqueue) at the end. Host
environment variables are restored to pre-run values; future Dashboard
source reuse still requires its host setting. On exception, the program
attempts to clear only its own c007 qdisc, records failure/cleanup results
and retains containers/logs for investigation; no automatic retry or image
build. If a forced termination prevents cleanup, verify with
`python scripts/network_emulation.py show` and explicitly clear c007 using
`python scripts/network_emulation.py clear --edge c007` only after confirming
project-owned netem. Failure may leave resource cache OFF; do not continue
other measurements until checking deployment. If completed and analysis
needs repeating, use --analyze-only with the same reference and matrix and
a fresh --output path. Analysis-only does not call Docker.

## Accounting and output

Outputs: network_ablation_summary.json, network_ablation_runs.csv,
network_ablation_aggregate.csv, network_ablation_pairs.csv,
network_ablation_pair_summary.csv, network_ablation_common_routes.csv,
plus matrix.json in matrix directory. All input paths and configuration
provenance are checked; the summary retains decisions by mode, policy
reason, per-target counts/bytes, fixed GT metrics and individual identities.
Common route comparisons align local source ID, frame and destination
within a block. Common *accepted* routes also report actual HTTP body
bytes; the full total includes any change in scheduling/ACK outcome.
No requirement for equal mode counts, handoffs or bytes. Differences
in scheduling/deferral are outcomes. For workload comparison require same
local tracking file, exact expected frame keys, target local Re-ID/match
work, predictive policy and fixed GT denominator. If gates fail, retain
all analysis, exit 2; GT recovery losses are descriptive, not grounds to
discard a run. Raw policy decisions are recomputed from their recorded
metrics/capabilities and per-target accepted history, not new live
measurements or independently reconstructed resource snapshots.
Body bytes are handoff HTTP JSON bodies only, not wire bytes/monitoring.
ACK-confirmed JPEG receiver Re-ID is counted separately from local target
matching Re-ID. In case of unconfirmed delivery, true total receiver work
is not asserted. Wall time excludes startup/extra warmup; peer HTTP RTT
includes endpoint work and is not a propagation delay measurement. Keep
all data; avoid claiming independent test-set or full MTMC accuracy.

## Local validation limits
Synthetic orchestration + real pure sharing-policy logic are tested in
smoke_test_network_ablation.py. No real container qdisc, GPU, physical
OpenVINO or CityFlow run is executed by this test; the actual matrix
validates those components on the workstation. Do not conflate policy
test success with a live JPEG/DEFER result.

## Compatibility patch: netem seed metadata

Some iproute2 versions report a numeric kernel seed with deterministic netem.
This is not an enabled random impairment by itself. The verifier now accepts
one decimal uint64 seed but still rejects other unplanned impairment options
and mismatched rate, delay, loss or limit. If an option is rejected, the
exception includes the actual root line and raw qdisc output. The initial
shape output is also retained in the matrix. The original traceback did not
include that line, so the seed explanation is a hypothesis until the quick
physical check succeeds.

After replacing the three Stage 5.3c files, re-run the smoke test and then:

```powershell
python scripts/run_network_ablation.py --netem-check-only
```

Requires three running containers and initially all noqueue. This checks the
three real profiles (30 Mbps/0 ms, 2 Mbps/0 ms, 2 Mbps/20 ms), clears c007
after each, and verifies noqueue. No tracking, image build, or recreation.
Keep the Dashboard and other experiments stopped. If it fails, retain the
printed root line and cleanup output and do not begin the long experiment.
If it passes, stage the three updated files and start the full matrix with
new output directory names. Keep any earlier incomplete matrix for diagnosis.
The pinned 5.3b reference SHA-256 is unchanged.
