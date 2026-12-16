# Stage 5.1.3b-2.1 — Live Preview Decoupling & UI Refinement

## Scope

Dashboard-controlled camera monitor is independent of the historical experiment selector. The Web Preview checkbox is a launch parameter, not a runtime toggle. No changes to tracking schedule, Re-ID, camera selection policy, time base, GT or transport. Use `feature/camera-selection`; do not merge into `main` or modify the teammate's predictive-handoff branch.

## Install

Extract ZIP directly into repository root (only new files). Stop the running tracking job, then stop the Dashboard before installation. Ensure the previous stage is committed and tracked files are clean.

```powershell
python scripts/install_live_preview_refinement.py
python scripts/install_live_preview_refinement.py --apply
git -c core.whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol --no-pager diff --check
python scripts/smoke_test_live_preview_refinement.py
python scripts/smoke_test_camera_selection_dashboard.py
python scripts/smoke_test_dashboard_control.py
python scripts/smoke_test_tracking_preview.py
```

If the installer rejects an anchor or line-ending mismatch, do not force installation. It checks tracked HEAD equality and all anchors before writing. No existing file is included in the ZIP.

## Live preview lifecycle

The Controller assigns a unique Job ID and passes it to the child in `MULTIEDGE_DASHBOARD_PREVIEW_JOB` only when preview is enabled. The existing `TrackingPreview` constructor registers its actual Run directory in `results/dashboard_control/<job_id>.preview-run`. The marker is written once, not at every frame. `/api/live-preview` resolves only this job's Run ID, uses the existing `preview_details` reader, and does not read the whole tracking log or search for the latest directory. Original `/api/preview?id=...` stays available. A disabled job never displays old frames. New jobs clear old images/event state. Completed/stopped/failed jobs retain available final frames with distinct labels until the next job. During warm-up the display waits for binding. When the Dashboard server restarts, there is no managed current Job until a new launch; old CLI jobs are not adopted automatically. The existing prohibition on concurrent CLI tracking still applies.

`/api/run`, historical Run selector and Follow Latest continue to drive experiment analysis only. The section divider now places the monitor above the experiment workspace.

## Additional UI

The Selection routes panel can show the latest complete decision or latest narrowed decision. Recent decisions are independently bounded to 20 complete groups per category (All, Narrowed, Fallback) using the existing log scan. Filters reset on historical Run changes. The model name and abbreviated SHA-256 retain full values in native tooltips. Video time displays three decimal places. Shadow-only statistics are hidden in other modes. Counts and actual/potential traffic semantics are unchanged.

## Manual validation

1. Restart Dashboard and hard refresh. Uncheck Follow Latest and select a historical run (e.g. 20261216_154640).
2. Start a Dashboard job in Active mode, 145–195 s, interval 10, Offset7=0, official model, Benchmark and Web Preview enabled. The monitor should display the new job's Run after warm-up, while history remains on the selected run. Switch history and verify the monitor does not reset. After completion, check final frames and COMPLETED state.
3. Start a new short job with Web Preview disabled. The old images must clear and PREVIEW DISABLED must appear. No preview snapshot should be produced by this new job.
4. On historical Active run 20261216_154932, check latest narrowed topology and Narrowed filter. The original 167 decisions / 15 filtered / 319 attempts / 945823 bytes must remain unchanged. Check Shadow and Broadcast views too.
5. API diagnostic: `Invoke-RestMethod http://127.0.0.1:8501/api/live-preview | Select-Object state,job_id,enabled,run_id` (do not print the full base64 frames).

This is functional testing, not performance benchmarking. Preview remains optional and adds overhead. Real Windows/Docker/GPU validation is required before commit. Do not commit generated results or temporary installer.
