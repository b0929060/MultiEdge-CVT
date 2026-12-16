# Stage 5.2e-4 — Integrated Dashboard

The dashboard is a read-only projection of the selected run plus the existing local tracking controller. It does not alter tracking, camera selection, predictive policy, resource cache, RPC, or the Edge image.

## Controls

- Camera selection: Broadcast / Shadow / Active (unchanged).
- Handoff schedule: Fixed / Shadow / Predictive; v1 / Cache-aware v2 when non-fixed. Fixed sends v1/default; the controller rejects an explicit Fixed + v2 request. Both schedule and camera selection independently require a safe catalog model when non-default. Predictive + Broadcast still requires a model.
- Existing local-only POST, qdisc detection, child process, stop and job-bound preview are preserved.
- Optimization settings are configured before starting the dashboard, not by the UI. The tracking child inherits the dashboard process's Source Reuse environment; the other settings belong to the containers.

## Selected run

`/api/run` now includes `predictive_view` and `predictive_config`. The same bounded complete-line JSONL scan supplies both camera and predictive projections. A `predictive_handoff` record is a pre-dispatch decision; subsequent `handoff` records for the same frame, local ID and global video time supply actual per-target outcomes. A missing ACK is pending/missing, not accepted. No dispatch is different from Defer. Shadow freshness is conditional and does not drive the real fixed schedule. Decision counts are not unique tracks, skipped requests or actual savings. The dashboard is a visualization, not the full offline audit. Counters from a partial run are provisional. The most recent 20 events in each independent category are retained. Log scans retain the existing 32 MiB cap. Missing accounting fields are unavailable, not fabricated zeros. Target Re-ID is from final summary only.

The historical compiled configuration is read only from `integration_config.json` or `openvino_tuning.json` with a matching run ID. Other runs (including new dashboard runs) may have no saved compiled report. `/api/deployment` is a manual, idle-only readback of fixed environment keys and the last compiled report in each current container, not a proof of ongoing model readiness or the historical run configuration. It never starts a warm-up. A missing or inconsistent report is displayed as unavailable. No Docker commands are run by the new panel during periodic refresh.

## Local validation

Use the `integration/predictive-performance` branch after merge commit. Stop dashboard and tracking. Extract archive to repo root; run `python scripts/install_integrated_dashboard.py` then `--apply`. Installer checks exact newline-normalized hashes from exported source and refuses changed tracked working trees. Remove installer and edits JSON only after tests. No image build required. Run `python scripts/smoke_test_integrated_dashboard.py` and existing dashboard/controller/preview smoke tests. Start dashboard with the established T2/reuse/cache configuration and RPC flags off. Select completed D2 (20261216_230400): 130 groups, 250 attempts/accepted, 130 source calls, 120 reuse hits, 385 resource fetches, 115 resource hits, 741365 HTTP body bytes; 1351 decisions, 373 skip refresh, 12 predictive share. Switch to A: 167 groups, 334 attempts, fixed, no predictive observations. Check current deployment separately when idle. Start a new Active + Predictive v2, 145–195 s, both targets, interval 10, offset7=0, benchmark and preview enabled. Inspect history switching during live preview. Compare actual log-derived counts with its own final summary; TTL hits and runtime can vary. Do not compare preview timing with uninstrumented runs. Stop dashboard before benchmarks.

No policy changes, no Dockerfile changes, no final evaluation or independent holdout claim.
