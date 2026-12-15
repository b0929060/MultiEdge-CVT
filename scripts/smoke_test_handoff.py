"""Smoke-test the existing Float32 Handoff API without video, models or GT.
Local mode starts/cleans up only its own three Python processes.
Compose mode runs from edge-c007 and contacts peers by Docker DNS.
"""
from __future__ import annotations

import argparse
import base64
import json
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
CAMERAS = ("c007", "c006", "c009")
OPENER = build_opener(ProxyHandler({}))


def call(url, path, body=None, expected=200):
    raw = None if body is None else json.dumps(body, allow_nan=False).encode("utf-8")
    request = Request(url + path, data=raw, headers={"Content-Type": "application/json"})
    start = time.perf_counter()
    try:
        with OPENER.open(request, timeout=5) as response:
            status, data = response.status, response.read()
    except HTTPError as exc:
        status, data = exc.code, exc.read()
    elapsed = (time.perf_counter() - start) * 1000
    if status != expected:
        raise RuntimeError(f"{path}: expected HTTP {expected}, got {status}: {data[:500]!r}")
    return json.loads(data), len(raw or b""), elapsed


def require(condition, message):
    if not condition:
        raise RuntimeError(message)
    print(f"[PASS] {message}", flush=True)


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def await_health(camera, url, proc=None):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"{camera} server exited with {proc.returncode}")
        try:
            health, _, _ = call(url, "/health")
        except (OSError, URLError, RuntimeError, ValueError):
            time.sleep(0.3)
            continue
        require(health.get("camera") == camera and health.get("status") == "ready", f"{camera} health check")
        return
    raise RuntimeError(f"Timed out waiting for {camera} at {url}")


def embedding(index):
    values = [0.0] * 512
    values[index] = 1.0
    return base64.b64encode(struct.pack("<512f", *values)).decode("ascii")


def run_checks(urls):
    token = uuid.uuid4().hex
    gid = "smoke-" + token
    # Synthetic video-clock namespace; not an actual capture timestamp.
    event_time = float(int(token[:8], 16) % 900_000_000 + 1000)
    lid = int(token[8:15], 16) * 4
    good, other = embedding(0), embedding(1)
    for camera in ("c006", "c009"):
        url = urls[camera]
        msg = {"event_id": str(uuid.uuid4()), "source_camera": "c007", "target_camera": camera,
               "global_id": gid, "event_time": event_time, "valid_until": event_time + 15,
               "embedding_b64": good}
        ack, size, rtt = call(url, "/handoff", msg)
        require(ack.get("accepted") is True and ack.get("event_id") == msg["event_id"]
                and ack.get("camera") == camera, f"c007 -> {camera} handoff accepted")
        print(f"       JSON body: {size} B; HTTP round trip: {rtt:.2f} ms")
        bad, _, _ = call(url, "/match", {"local_id": lid + 1, "event_time": event_time + 1,
                                             "embedding_b64": other, "threshold": 0.9})
        require(bad.get("matched") is False and bad.get("reason") == "low_similarity", f"{camera} rejects orthogonal feature")
        expired, _, _ = call(url, "/match", {"local_id": lid + 2, "event_time": event_time + 30,
                                                 "embedding_b64": good, "threshold": 0.9})
        require(expired.get("matched") is False and expired.get("reason") == "no_valid_candidate", f"{camera} rejects expired event")
        matched, _, _ = call(url, "/match", {"local_id": lid, "event_time": event_time + 2,
                                                 "embedding_b64": good, "threshold": 0.9})
        require(matched.get("matched") is True and matched.get("global_id") == gid
                and matched.get("event_id") == msg["event_id"], f"{camera} assigns expected Global ID")
        identities, _, _ = call(url, "/identities")
        require(any(r.get("local_id") == lid and r.get("global_id") == gid for r in identities),
                f"{camera} identity registry updated")
        wrong = dict(msg, target_camera="c007", event_id=str(uuid.uuid4()))
        call(url, "/handoff", wrong, expected=400)
        print(f"[PASS] {camera} rejects wrong target camera")
    print("[OK] Synthetic Handoff smoke test passed (not real vehicle accuracy).", flush=True)


def local():
    processes = []
    urls = {}
    with tempfile.TemporaryDirectory(prefix="multiedge-smoke-") as temp:
        files = []
        try:
            for camera in CAMERAS:
                port = available_port()
                path = Path(temp) / f"{camera}.log"
                log = path.open("wb")
                files.append((path, log))
                proc = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "edge_server.py"),
                                         "--camera", camera, "--port", str(port)],
                                        cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                processes.append(proc)
                urls[camera] = f"http://127.0.0.1:{port}"
                await_health(camera, urls[camera], proc)
            run_checks(urls)
        except Exception:
            for path, log in files:
                log.flush()
                print(f"\n--- {path.name} ---\n{path.read_text(encoding='utf-8', errors='replace')[-4000:]}", file=sys.stderr)
            raise
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.terminate()
            for proc in processes:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for _, log in files:
                log.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("local", "compose"), default="local")
    args = parser.parse_args()
    if args.mode == "local":
        local()
    else:
        urls = {c: f"http://edge-{c}:8000" for c in CAMERAS}
        for camera, url in urls.items():
            await_health(camera, url)
        run_checks(urls)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
