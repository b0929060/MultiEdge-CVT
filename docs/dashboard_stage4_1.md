# Stage 4.1 — Read-only monitoring dashboard

Run on Windows Host from repository root in the existing `edge` Conda environment. Python standard library only; no npm, CDN, Dockerfile change or new dependencies. Start the four existing Compose files and run `python scripts/run_dashboard.py`. Browse http://127.0.0.1:8501. Stop the dashboard with Ctrl+C (containers stay running). Optional `--port 8502` if port is occupied. Use only on your trusted local workstation.

- Live `/resources` from host ports c007:8007, c006:8006, c009:8009, polled approximately every 2 seconds after each request finishes. Missing/stale data is not a zero value. Model readiness and counts refer to the shared Re-ID worker, not YOLO/ByteTrack.
- Run list and selected run are refreshed approximately every 3 seconds. Select a newly created run in the dropdown if an older run remains selected. Partial JSONL is read without counting incomplete final lines. Final summary is used when available. No summary does not prove a process is still running. Last 60 decision/match records, first 100 final identity mappings. Log scanning capped at 32 MiB; larger logs are not scanned. No fake data fallback.
- Actual inter-edge JSON payload bytes and mean HTTP RTT come from `result.transmission` in handoff records. No Ethernet/IP/HTTP headers or host relay included. Bandwidth is configured, not measured. The topology is logical HTTP probe connectivity, not physical camera topology.
- Historical run results and live node state are independent. Match rate is not accuracy; assignments are predictions. `adapter_wall_s` is elapsed time from TrackingIntegration initialization through finish (includes tracking loop), not an isolated sum of adapter calls; the dashboard labels it Elapsed s.
- Read-only server binds to loopback and only exposes fixed routes. Do not expose it to the LAN. No network control, tracking subprocess control or live video in this stage.

## Test

`python scripts/smoke_test_dashboard.py` uses temporary synthetic log fixtures and mocked node state. Then verify actual Docker API, run selection, and offline display locally. Stop dashboard during controlled performance runs to avoid polling overhead.

## Commit

Add `dashboard/index.html dashboard/app.js dashboard/style.css scripts/run_dashboard.py scripts/smoke_test_dashboard.py docs/dashboard_stage4_1.md` explicitly. Do not add experiment logs, datasets or model weights.
