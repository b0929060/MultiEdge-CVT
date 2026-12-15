# Multi-mode Docker integration

Stack `feature/resource-monitor` into `feature/multi-mode-sharing`. Preserve both route installers in edge_server.py. The Dockerfile must copy src/embedding_codec.py, src/multi_mode_sharing.py and scripts/smoke_test_multimode_compose.py, and install docker/requirements-multimode.txt before USER edgeuser. Add those paths to the .dockerignore allowlist. No model weights or dataset enter the build context.

Run with docker-compose.yml, docker-compose.netem.yml, docker-compose.monitor.yml. Execute `python scripts/smoke_test_multimode_compose.py` inside edge-c007. The test expects a model-free image (JPEG HTTP 503). This is intentional: it validates the failure path, not JPEG model inference. Actual JPEG success requires adding OpenVINO, src/reid.py and a read-only model bind mount in a later stage; a test extractor must never be enabled on normal Edge services.

Run existing resource API and legacy handoff regression tests. For low bandwidth testing, shape c007 egress (the sender of the request body), not just c009. Compare JSON body bytes and RTT, not real tracking accuracy. Remove shaping afterward. One sample per mode per peer is a smoke check, not a performance benchmark.
