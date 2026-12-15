# Network emulation (Docker / WSL 2)

This opt-in overlay adds NET_ADMIN to the three lab containers, not full privileged mode. The FastAPI service remains non-root; only `tc` commands execute as root inside the selected container. Use only for the controlled local lab.

## Setup

In the existing Dockerfile, immediately after `WORKDIR /app`, add:

```dockerfile
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends iproute2 iperf3 && rm -rf /var/lib/apt/lists/*
```

Run from repository root in PowerShell:

```powershell
docker compose -f docker-compose.yml -f docker-compose.netem.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.netem.yml up -d --build
```

## Baseline and deterministic shaping

```powershell
python scripts/network_emulation.py clear
python scripts/network_emulation.py probe --count 10
python scripts/network_emulation.py set --edge c006 --delay-ms 20 --rate-mbps 10
python scripts/network_emulation.py set --edge c009 --delay-ms 80 --rate-mbps 2
python scripts/network_emulation.py show
python scripts/network_emulation.py probe --count 10
docker compose -f docker-compose.yml -f docker-compose.netem.yml exec -T edge-c007 python scripts/smoke_test_handoff.py --mode compose
```

`netem` shapes outgoing traffic on eth0, not individual camera pairs. A request/response is affected by the configured egress on both endpoints, and TCP handshake/acknowledgments, serialization and retransmissions can add delay. The above test leaves c007 unrestricted. The rate is an approximate link shaping setting, not measured available bandwidth. The qdisc is transient; recreation resets it.

## Rate check and optional loss

Use reverse iperf3 mode to test c009's shaped egress (server sends data). Run server then client:

```powershell
docker compose -f docker-compose.yml -f docker-compose.netem.yml exec -d edge-c009 iperf3 -s -1
docker compose -f docker-compose.yml -f docker-compose.netem.yml exec -T edge-c007 iperf3 -c edge-c009 -R -t 10
```

Then test random loss separately:

```powershell
python scripts/network_emulation.py set --edge c009 --delay-ms 80 --rate-mbps 2 --loss-pct 2
python scripts/network_emulation.py probe --count 30
python scripts/network_emulation.py show --edge c009
python scripts/network_emulation.py clear
```

Inspect qdisc dropped counters and probe success/RTT. TCP can recover packet loss; HTTP failure rate is not packet loss rate. Short experiments may observe no drops. Do not require all application smoke tests to pass under random loss. Clear shaping before normal tests and when finished.

To stop all containers use the same two compose files with `down`. A WSL kernel without sch_netem support can reject the command; capture the error instead of enabling privileged mode. The tool assumes eth0 is the single Docker bridge interface. No host network settings are modified.
