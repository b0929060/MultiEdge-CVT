# Multi-mode information sharing — Stage 1

From the repository root, with the existing `edge` Python environment:

```powershell
python scripts/install_multi_mode.py
python scripts/smoke_test_multi_mode.py
```

The installer adds a small registration block to the existing `scripts/edge_server.py` before its main guard. It checks the structure first, preserves existing code and line endings, and is idempotent. Inspect `git diff -- scripts/edge_server.py`. It may be retained as a reproducible integration helper.

`POST /handoff/multi` accepts common identity/time metadata plus a `payload` encoded using the existing `src/embedding_codec.py`. Float32 and Int8 carry source-computed embeddings; JPEG carries only a BGR crop encoded as JPEG. The receiving server lazily loads the existing VehicleReID model for JPEG, or returns HTTP 503 if unavailable. It then uses the existing handoff inbox and `/match` algorithm. Legacy `/handoff` and `/match` remain unchanged. Video timestamps, not wall clock, are used for matching. `peer_url` is explicit for later Docker service discovery.

The default smoke test launches the actual server as a subprocess on a free localhost port with a **test-only deterministic image descriptor** in place of VehicleReID. It validates HTTP, matching, legacy compatibility, invalid requests and actual JSON body bytes. It does not measure model accuracy or true offload speed. Run with the real model after obtaining the weights:

```powershell
python scripts/smoke_test_multi_mode.py --reid-model models/vehicle_reid.onnx
```

Production uses the real model, defaults to `models/vehicle_reid.onnx`, and optionally accepts the `MULTIEDGE_REID_MODEL` environment variable. Keep models and results out of Git. `receiver_reid_ms` includes lazy initialization on first JPEG; warm up before performance experiments. `payload_bytes` counts serialized HTTP request body only, not headers or wire overhead. `encode_ms` excludes source Re-ID. No extra dependency beyond existing NumPy, OpenCV, requests, FastAPI, Pydantic v2, Uvicorn; real JPEG inference also needs OpenVINO.

Remaining: connect live tracking/replay caller to `send_multimode_handoff`, decide mode before extracting source embedding (actual source offload), configure Docker dependencies and model mount, validate real vehicle data and compare accuracy, resource use and latency. This is a local experiment API, not hardened for untrusted network exposure.
