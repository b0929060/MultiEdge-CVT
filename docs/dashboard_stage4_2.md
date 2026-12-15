# Stage 4.2 — Experiment Control

Install on the Stage 4.1.1 dashboard branch after the `top()` to `renderTopologyStatus()` fix. Stop the dashboard and any tracking experiment. Extract the package, run `git apply --check dashboard_control.patch`, then `git apply dashboard_control.patch`. Run `python scripts/smoke_test_dashboard_control.py` and `python scripts/smoke_test_dashboard.py`. Start the existing four-compose stack (`docker-compose.yml`, `.netem.yml`, `.monitor.yml`, `.reid.yml`) as before and run `python scripts/run_dashboard.py` in the edge Conda environment. No image rebuild or new dependency is required. Hard-refresh the browser.

## Control workflow

1. Read current settings (actual `tc qdisc` output). Select c007 and apply 2 Mbps, 20 ms, 0% loss. The controller calls the existing network emulation CLI; its safeguards for unrelated qdiscs remain intact.
2. Run the default 145–150 s benchmark. The controller reads c007's actual configured egress rate at launch and supplies it as `--adaptive-bandwidth-mbps`. With noqueue the parameter is omitted (unknown). Unrecognized qdisc/rate blocks launch instead of fabricating bandwidth. The existing tracking preflight warms cold models automatically.
3. Observe running/exited state, stdout/stderr, and follow latest experiment. Expect primarily Int8 under the 2 Mbps configured source limit, subject to actual policy conditions. Confirm final summary separately; a zero exit code alone does not prove match accuracy or complete data.
4. After exit, clear c007 shaping. Run again under unknown bandwidth, expecting primarily Float32. Use identical video range and settings when comparing results.
5. To test stopping, start a longer run, request stop, and wait until the child exits. Stop sends Windows CTRL_BREAK_EVENT (POSIX SIGINT) to the dashboard-created process group; it does not force-kill or guarantee a complete summary. Partial logs are retained. If stop fails, inspect the process and output before doing anything else. Do not run another tracker simultaneously.

## Scope and safety

Loopback only, same-origin JSON POST with a required custom header, fixed command arguments, no shell. Dashboard manages only its own tracking child, not other terminal sessions. Network mutation and duplicate starts are blocked while that child is active; CLI or other dashboard instances can bypass that local lock, so use one dashboard and no external mutations during a run. Keep dashboard running until the child exits; closing the browser does not stop the child. Do not shut down/restart the server mid-run: child may survive and new server cannot reconnect to it. No network condition reset is automatic; clear explicitly. Configured bandwidth is not measured throughput. Controls limited to validated S02 time window 145–195 s and offset -8. Output stored under `results/dashboard_control/`, tracking outputs remain under `results/adaptive_tracking/`. Do not commit experiment outputs. No video streaming yet.

## Verification

Controller and HTTP smoke tests use mocked Docker and tracking processes. Existing dashboard tests use temporary records. Chromium UI tested with injected mock API responses (local browser navigation blocked in build environment). Actual Docker/Windows process signaling and real inference must be checked on the workstation. For formal timing measurements, use the existing CLI benchmark with dashboard stopped to avoid monitoring overhead.
