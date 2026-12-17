# Stage 5.4 — Final experiment evidence consolidation

The four earlier experiment stages are completed. This stage is read-only:
no tracking, Docker, network shaping, model or Dashboard changes. It pins the
exact reported summary and matrix bytes (SHA-256), checks the chain of
references, validates recorded run order/workload, recomputes all aggregates
and paired differences, checks the recorded GT no-loss and actual JPEG
evidence, and creates report-ready tables and figures. It does not rerun the
underlying raw-event or GT evaluation.

## Run locally

Requires the existing edge environment with Python 3, matplotlib and numpy.
Keep the four original result directories under results/performance_profiling.
Do not rename or rewrite the summary or matrix contents. The program finds
the original file bytes by hash rather than simply picking the newest run.

PowerShell from the repository root:

    git status --short
    git branch --show-current
    python -c "import matplotlib,numpy; print(matplotlib.__version__)"
    python scripts/smoke_test_final_experiment_report.py --results-root results/performance_profiling
    if ($LASTEXITCODE -ne 0) { throw "Evidence audit failed" }

    $stamp = Get-Date -Format yyyyMMdd_HHmmss
    $finalReport = "results/performance_profiling/stage54_final_report_$stamp"
    python scripts/build_final_experiment_report.py --results-root results/performance_profiling --output "$finalReport"
    if ($LASTEXITCODE -ne 0) { throw "Report generation failed" }
    Get-Content (Join-Path $finalReport "provenance.json")
    Get-ChildItem "$finalReport"

Expected: 56 runs reconciled; manifests verified 4/4. All four original
manifests are required by default. If anything is missing, preserve the
original output and locate the pinned file. A deliberately named option
--allow-missing-manifests is for an incomplete review preview only, not
final evidence. It displays the missing provenance explicitly.
The provided review package was generated with 2/4 actual matrices
available (5.3a and 5.3c); 5.3b and 5.3d hashes are recorded by their
analysis summaries. The workstation should have all four.

The output is a new folder: final_experiment_report.md, provenance.json,
run_metrics.csv, case_metrics.csv, paired_metrics.csv, pair_summary.csv,
and four chart pairs under figures/ (PNG + SVG). The CSV comparisons are
within-stage, paired by block; positive reduction_fraction means a smaller
metric. Figures report means and observed min-max, not confidence intervals.
The Markdown report includes exact definitions, scope and limitations.
Original logs/GT evaluations and inputs must still be retained.

Stage and commit only the three newly added source/documentation files:

    git add scripts/build_final_experiment_report.py scripts/smoke_test_final_experiment_report.py docs/final_experiment_consolidation.md
    git diff --cached --check
    git diff --cached --stat
    git status --short
    git commit -m "docs: consolidate final paired experiment evidence"
    git push origin integration/predictive-performance

Do not blindly add generated run/results directories; preserve results in
the separate report/evidence package and existing ignored results storage.

## Next: demo and delivery validation

After the 4/4 manifest check, run final system demo in its own stage.
Check 3/3 edge health, normal noqueue and intended CPU limits, intended P3
environment, active/predictive config, tracking preview and historical
selection independence. Run one realistic demo with preview enabled;
do not mix its time with the benchmark results. Use the independently
documented low-bandwidth and CPU-limited experiment results for Int8/JPEG,
rather than requiring a live mode change on every demo. Restore baseline
conditions. Confirm a teammate can follow repository setup instructions,
and document the host GPU detector/tracker versus containerized CPU Re-ID
architecture accurately. Raw results and the exact project commit must
remain available to the team. No unrelated UI redesign.
