# Stage 5.5a — Final system acceptance

This stage adds validation only. No changes to tracking, predictive schedule,
sharing policy, Docker images or Dashboard interface. It requires the exact
same core source fingerprint as reported in Stage 5.3d, excluding the Stage
5.4 and 5.5a reporting/validation additions. Prior experiment summaries and
all four manifests must still be available.

## What is automated and what is manual?

- 31 selected offline regression scripts, each with separate logs, in a clean
  subprocess environment (experimental MULTIEDGE flags removed, individual
  tests may explicitly set their own values). Includes synthetic policy,
  Re-ID, camera selection, predictive stages, reuse/cache, Dashboard,
  all four ablations and final report verification. No live Compose tests
  that send handoff/reset events are executed against your real containers.
- Idle deployment: GET direct health, GET Dashboard resources and deployment,
  actual OpenVINO report/image/settings, source/receiver limits, monitor
  budgets, peer probes, normal root qdisc status. Inputs compared byte-for-byte
  with the pinned CPU matrix. Dashboard static files and historical A run
  checked. Requires already warm P3 (Stage 5.3d restored deployment).
- Watch ONE manually started Dashboard demo; verify new job, binding to its
  own run, all three preview frame sequences advance, history API read leaves
  that binding intact, completion and final log-accounting/frames match,
  deployment is unchanged and ready at end. This is GET-only, no automatic
  start, stop, warm-up, reset, container recreation or network shaping.
- Manual browser checklist: visual display and controls, not inferred from
  API success. No claim of new GT/accuracy or benchmark improvement from this
  preview-enabled demonstration. No live forced network or CPU limit tests.

## Procedure (PowerShell, edge environment, repo root)

Ensure no Dashboard or other tracking process is running. Containers may
remain running. Extract the ZIP in the repository root.

    git branch --show-current
    git status --short
    python scripts/smoke_test_final_acceptance.py
    if ($LASTEXITCODE -ne 0) { throw "Acceptance smoke failed" }

    git add scripts/run_final_acceptance.py scripts/smoke_test_final_acceptance.py docs/final_acceptance.md
    git diff --cached --check
    if ($LASTEXITCODE -ne 0) { throw "Diff check failed" }

    $stamp = Get-Date -Format yyyyMMdd_HHmmss
    $acceptance = "results/performance_profiling/stage55a_acceptance_$stamp"
    python scripts/run_final_acceptance.py --phase regression --output "$acceptance"
    if ($LASTEXITCODE -ne 0) { throw "Regression failed; inspect regression_logs" }

Expected 31 selected tests pass. Test failures are recorded independently,
including full stdout/stderr; do not delete tests or relax checks to pass.
If a regression fails, send its log. No rerun of the 56 experiment jobs.

In a SECOND PowerShell terminal at the same repository root (edge environment):

    $env:MULTIEDGE_OV_PROFILE = "t2"
    $env:MULTIEDGE_SOURCE_REUSE = "1"
    $env:MULTIEDGE_RESOURCE_CACHE = "1"
    $env:MULTIEDGE_RPC_KEEPALIVE = "0"
    $env:MULTIEDGE_RPC_DIAGNOSTICS = "0"
    python scripts/run_dashboard.py

Do not rebuild images or recreate containers unless investigating a specific
deployment problem after preserving evidence. Prior P3 restored images and
reports should already be usable. If model ready is false or compiled report
missing after a restart, confirm Dashboard is idle and no other tracking is
running, then explicitly warm once in a separate terminal:

    python -c "import sys;sys.path.insert(0,'scripts');from run_openvino_tuning import warm;warm()"

This is a warm-up outside the demo, not an acceptance runner action. If
health, image ID, quota, qdisc or environment differs, inspect rather than
blindly alter the reference or clear an unknown qdisc. Check the actual
Dashboard Host source reuse flag (host process only).

Open http://127.0.0.1:8501 in the browser. Keep the Dashboard idle.
In the FIRST terminal, retaining the same $acceptance:

    python scripts/run_final_acceptance.py --phase preflight --output "$acceptance"
    if ($LASTEXITCODE -ne 0) { throw "Deployment preflight failed" }

Expected 3 ready nodes, 6 directed healthy probes, T2, 1 core/512 MiB each,
normal noqueue, historical A readback. Then:

    python scripts/run_final_acceptance.py --phase watch --output "$acceptance"

Wait for the observer's "Waiting for NEW Dashboard ... job" line. Now start
one demo using the browser:

| Setting | Value |
|---|---|
| Camera Selection | Active |
| Handoff Schedule | Predictive |
| Predictive Policy | Cache-aware v2 |
| Camera model | S02_train_000_130_official |
| Start / End | 145 / 195 |
| Re-ID interval | 10 |
| Target | c006 + c009 |
| Offset7 | 0 |
| Benchmark | ON |
| Web Preview | ON |
| Actual source qdisc | noqueue |

Do not apply new network shaping; rate input text is not applied cap.
While running, switch the selected historical experiment to a completed
Broadcast/Fixed run. Observe that the upper three live feeds still update
from the current job and lower panels show the selected historical run.
Then select the current/newest experiment. Do not launch a second job while
the observer is active.

### Manual browser checklist (record observations)

- [ ] 3/3 ONLINE and 3/3 READY in the Dashboard.
- [ ] All three live camera previews are visible and update; local/global IDs
  and tracks can be seen. Source/receiver labels are correct.
- [ ] Uncheck Follow latest (experiment), choose a completed historical run.
  Live preview continues the same current job; historical panels change.
- [ ] After choosing the current experiment again, selection and predictive
  panels show appropriate Active and cache-aware v2 settings and logged costs.
- [ ] Completion shows EXITED_OK / completed final available frames (not fake
  live animation). History shows new experiment and result counts.
- [ ] The existing preview-off coupling, Stop, invalid requests, busy guard
  and idle deployment readback are also covered by synthetic regressions.
  No live second tracking job needed for these checks.

Watcher waits up to 900 s, writes acceptance_summary.json after success, and
never stops an active job on error/timeout. If it fails, preserve
failure_watch.json and Dashboard logs, tell the assistant the actual state
before another run. GET-only history API independence does not prove browser
DOM behavior: report manual checks and, if convenient, screenshots.

## Artifacts and handover

    Get-Content (Join-Path $acceptance "acceptance_summary.json")
    Get-ChildItem "$acceptance"

Send acceptance_summary.json plus manual observations. If failure, send the
failure_<phase>.json and relevant regression log. Source HEAD/fingerprint
must not change between phases; commit only after validation. Report generated
evidence outside Git's source commit (ignored results tree). Do not compare
demo wall/FPS with the Stage 5.3 preview-off experiment. New Dashboard demo
may not have a historical saved compiled report; current deployment is
separately recorded in acceptance, not invented as historical data.

## Validation limits

The new smoke test exercises job config, JPEG marker validity, matching
compiled environment and projection counters, rejection controls, and a
mock watching lifecycle. It does not run the 31 regressions on your machine,
Docker, the live browser or actual video. The workstations' real validation
steps are required.
