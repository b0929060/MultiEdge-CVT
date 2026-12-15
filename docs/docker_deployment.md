# Docker Multi-Edge Deployment — Stage 1

This development-only setup runs the existing `scripts/edge_server.py` API in three isolated Linux services. It does **not** run YOLO, Re-ID inference or real video replay. It deliberately retains the existing Float32 protocol and Windows host ports, with published ports bound to loopback only. The endpoints are unauthenticated, including `/reset`; do not expose them to untrusted networks.

## Existing server change

Apply the separately supplied `edge-server-host.patch` once to add `--host` (default `127.0.0.1`) and pass it to Uvicorn. The Docker commands use `0.0.0.0` *inside* each container; ordinary local execution keeps its original behavior.

## Local smoke test (Windows, no Docker)

From the repository root in the existing `edge` environment:

```powershell
python scripts/smoke_test_handoff.py --mode local
```

Starts and terminates three private server processes on temporary ports. It uses synthetic 512-dimensional vectors to exercise health, handoff, low similarity, expiry, matching, identity registry and wrong target rejection. No dataset or model required.

## Docker smoke test (after WSL2/Docker Desktop work)

```powershell
docker compose config --quiet
docker compose up -d --build
docker compose ps
docker compose exec -T edge-c007 python scripts/smoke_test_handoff.py --mode compose
docker stats --no-stream
docker compose down
```

Run after all services become healthy. Compose mode contacts peer service names over Docker bridge networking. Each service has a 1 CPU / 512 MiB limit, provisional for API-only tests; the later AI pipeline needs separate sizing. `docker compose down` removes the development containers and their in-memory state. This smoke test is not a benchmark, accuracy evaluation or network emulation. HTTP latency is a client round trip; JSON body bytes exclude HTTP/TCP headers. Existing host-side replay can use the original localhost ports when real feature events arrive. The existing client still uses localhost for host-side replay; a generalized in-container client, tc/netem, resource monitoring and adaptive sharing are later work.
