FROM python:3.10-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends iproute2 iperf3 libgomp1 && rm -rf /var/lib/apt/lists/*
COPY docker/requirements-edge.txt /app/requirements-edge.txt
RUN python -m pip install --no-cache-dir -r requirements-edge.txt
RUN useradd --create-home --uid 10001 edgeuser
COPY scripts/edge_server.py scripts/smoke_test_handoff.py /app/scripts/
COPY requirements-monitor.txt /app/requirements-monitor.txt
RUN python -m pip install --no-cache-dir -r requirements-monitor.txt
COPY src/resource_monitor.py src/resource_api.py /app/src/
COPY scripts/smoke_test_resource_api.py /app/scripts/
COPY docker/requirements-multimode.txt /app/requirements-multimode.txt
RUN python -m pip install --no-cache-dir -r requirements-multimode.txt
COPY src/embedding_codec.py src/multi_mode_sharing.py /app/src/
COPY scripts/smoke_test_multimode_compose.py /app/scripts/
COPY src/sharing_policy.py src/adaptive_runtime.py /app/src/
COPY configs/sharing_policy.json /app/configs/
COPY scripts/smoke_test_adaptive_compose.py /app/scripts/
COPY docker/requirements-reid.txt /app/requirements-reid.txt
RUN python -m pip install --no-cache-dir -c /app/requirements-edge.txt -r /app/requirements-reid.txt && python -m pip check
COPY src/reid.py /app/src/
COPY scripts/smoke_test_real_reid.py /app/scripts/
COPY src/reid_workload.py /app/src/
COPY scripts/smoke_test_reid_workload_compose.py /app/scripts/
COPY src/adaptive_api.py src/source_embedding_reuse.py src/edge_timing.py /app/src/
COPY src/openvino_tuning.py /app/src/
COPY src/resource_snapshot_cache.py /app/src/
COPY scripts/smoke_test_openvino_tuning.py /app/scripts/
COPY scripts/smoke_test_edge_timing.py /app/scripts/
COPY scripts/smoke_test_adaptive_live_compose.py /app/scripts/
COPY scripts/tracking_rpc.py scripts/rpc_http_client.py /app/scripts/
COPY scripts/smoke_test_rpc_keepalive.py /app/scripts/
USER edgeuser
ENTRYPOINT ["python", "scripts/edge_server.py"]
