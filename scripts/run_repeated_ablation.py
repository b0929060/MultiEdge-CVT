"""Stage 5.3a: four counterbalanced blocks on the existing S02 development window."""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import platform
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
CAMERAS = ("c007", "c006", "c009")
CASES = {
    "A": ("broadcast", "fixed"),
    "B": ("active", "fixed"),
    "C2": ("broadcast", "predictive"),
    "D2": ("active", "predictive"),
}
# Williams design: each case appears in each position once, every ordered
# adjacent pair occurs once within a block. No interval or policy tuning.
BLOCKS = (
    ("A", "B", "D2", "C2"),
    ("B", "C2", "A", "D2"),
    ("C2", "D2", "B", "A"),
    ("D2", "A", "C2", "B"),
)
PAIRS = (("A", "B"), ("A", "C2"), ("B", "D2"), ("C2", "D2"), ("A", "D2"))
ENV = {
    "MULTIEDGE_OV_PROFILE": "t2",
    "MULTIEDGE_RESOURCE_CACHE": "1",
    "MULTIEDGE_SOURCE_REUSE": "1",
    "MULTIEDGE_RPC_KEEPALIVE": "0",
    "MULTIEDGE_RPC_DIAGNOSTICS": "0",
}
MODEL = "results/spatiotemporal/S02_train_000_130_official/camera_model.json"
FIXED = "results/camera_selection/S02_145_195_fixed.json"
DATASET = "datasets/CityFlowV2"
GT = DATASET + "/validation/S02"
TS = DATASET + "/cam_timestamp/S02.txt"
REID = "models/vehicle_reid.onnx"
DETECTOR = "models/yolo11n.pt"
SCOPE = "repeated normal-network ablation on already-used S02 145-195 s development interval; not independent holdout"
METRICS = (
    "frames", "adapter_wall_s", "adapter_fps", "host_rpc_mean_ms", "host_rpc_p95_ms",
    "peer_http_rtt_mean_ms", "peer_http_rtt_p95_ms", "groups", "handoffs",
    "source_reid", "reuse_hits", "target_reid", "total_reid", "http_body_bytes",
    "resource_fetches", "resource_hits", "transmissions", "accepted", "float32", "int8", "jpeg", "defer",
    "match_attempts", "matched", "unmatched", "schedule_evaluated", "skip_refresh", "predictive_share",
    "fixed_opportunities",
    "verified_first", "verified_any", "fixed_first_fraction", "fixed_any_fraction",
    "wrong_first", "unknown_first", "correct_first_assignments",
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def utc():
    return datetime.now(timezone.utc).isoformat()


def hash_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def input_paths():
    return [MODEL, FIXED, TS, REID, DETECTOR] + [
        f"{GT}/{c}/{name}" for c in CAMERAS for name in ("vdo.avi", "gt/gt.txt")
    ]


def inventory(root):
    result = {}
    for rel in input_paths():
        p = root / rel
        a = p.stat()
        require(p.is_file() and a.st_size > 0, f"missing/empty input: {rel}")
        digest = hash_file(p)
        b = p.stat()
        require((a.st_size, a.st_mtime_ns) == (b.st_size, b.st_mtime_ns), f"changed while hashing: {rel}")
        result[rel] = dict(sha256=digest, size=a.st_size, mtime_ns=a.st_mtime_ns)
    return result


def quick_check(root, records):
    for rel, row in records.items():
        s = (root / rel).stat()
        require((s.st_size, s.st_mtime_ns) == (row["size"], row["mtime_ns"]), f"input changed: {rel}")


def validate_inputs(root, records):
    fixed = load(root / FIXED)
    model = load(root / MODEL)
    require(fixed["schema_version"] == 1, "unsupported fixed GT set")
    require(records[MODEL]["sha256"] == fixed["model_sha256"], "fixed/model hash mismatch")
    require(model["scenario"] == "S02" and model["source"] == "c007" and set(model["targets"]) == set(CAMERAS[1:]), "wrong model scenario/cameras")
    require(model["split"]["train_start_s"] == 0 and model["split"]["train_end_exclusive_s"] == 130, "unexpected training split")
    params = fixed["parameters"]
    context = params["camera_context"]
    require(context["scenario"] == "S02" and context["start_s"] == 145 and context["end_s"] == 195, "wrong fixed GT development window")
    require(context["timestamp_sha256"] == model["timestamp_sha256"] == records[TS]["sha256"], "timestamp hash mismatch")
    require(context["cameras"] == model["cameras"], "fixed/model camera metadata mismatch")
    require(set(context["manual_offsets_s"]) == set(CAMERAS) and all(v == 0 for v in context["manual_offsets_s"].values()), "official offsets required")
    expected = dict(reid_interval=10, reid_history=5, imgsz=640, conf=.25, benchmark=True,
                    web_preview=False, adaptive_ttl=15., adaptive_threshold=.4, adaptive_bandwidth_mbps=None)
    require(all(params[k] == v for k, v in expected.items()), "fixed GT parameters differ")
    for c in CAMERAS:
        digest = records[f"{GT}/{c}/gt/gt.txt"]["sha256"]
        require(digest == fixed["gt_sha256"][c] == model["input_sha256"][c], f"{c}: GT hash mismatch")
    keys = {(r["camera"], r["gt_id"]) for r in fixed["opportunities"]}
    require(len(keys) == len(fixed["opportunities"]) > 0, "invalid fixed GT opportunities")
    return fixed


def expected_frame_keys(fixed):
    # Match tracker start seek (floor) and end-exclusive global-time stop,
    # NOT the GT evaluator's half-open opportunity denominator.
    ctx = fixed["parameters"]["camera_context"]
    keys = []
    for c in CAMERAS:
        m = ctx["cameras"][c]
        start = math.floor(max(0.0, ctx["start_s"] - m["offset"]) * m["fps"] + 1e-8)
        for i in range(start, int(m["frames"])):
            if i / m["fps"] + m["offset"] >= ctx["end_s"]:
                break
            keys.append((c, i+1))
    return sorted(keys)


def host_metadata():
    packages = {}
    for name in ("torch", "torchvision", "ultralytics", "opencv-python", "opencv-python-headless", "numpy", "scipy"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return dict(platform=platform.platform(), python=sys.version, executable=sys.executable, packages=packages)


def plan():
    return [
        dict(block=i, position=j, case=case)
        for i, block in enumerate(BLOCKS, 1)
        for j, case in enumerate(block, 1)
    ]


def args_for(root, case):
    cm, sm = CASES[case]
    args = ["--adaptive", "--benchmark", "--start", "145", "--end", "195",
            "--offset6", "0", "--offset7", "0", "--offset9", "0",
            "--reid-interval", "10", "--reid-history", "5", "--imgsz", "640",
            "--conf", "0.25", "--adaptive-ttl", "15", "--adaptive-threshold", "0.4",
            "--adaptive-target", "both", "--camera-selection", cm,
            "--camera-model", str(root / MODEL), "--handoff-schedule", sm]
    if sm == "predictive":
        args += ["--predictive-policy", "v2"]
    return args


def verify_network(backend):
    output = backend.cmd([sys.executable, "scripts/network_emulation.py", "show"], capture=True)
    current = None
    roots = {}
    for line in output.splitlines():
        match = re.fullmatch(r"=== edge-(c00[679]) \(eth0 egress\) ===", line.strip())
        if match:
            current = match.group(1)
            require(current not in roots, "duplicate netem report")
            roots[current] = []
        elif line.strip().startswith("qdisc ") and " root " in line:
            require(current is not None, "qdisc missing camera")
            roots[current].append(line.strip())
    require(set(roots) == set(CAMERAS) and all(len(v) == 1 and v[0].startswith("qdisc noqueue ") for v in roots.values()),
            "expected noqueue root qdisc on all cameras; stop other jobs and clear project netem first")
    return output


def source_state(backend):
    require(backend.cmd(["git", "branch", "--show-current"], capture=True).strip() == "integration/predictive-performance", "wrong branch")
    require(not backend.cmd(["git", "diff", "--name-only"], capture=True).strip(), "unstaged tracked modifications; stage the approved experiment files first")
    require(not backend.cmd(["git", "diff", "--name-only", "--diff-filter=U"], capture=True).strip(), "unresolved merge")
    tracked = set(backend.cmd(["git", "ls-files", "scripts/run_repeated_ablation.py", "scripts/smoke_test_repeated_ablation.py", "docs/repeated_ablation.md"], capture=True).splitlines())
    require(tracked == {"scripts/run_repeated_ablation.py", "scripts/smoke_test_repeated_ablation.py", "docs/repeated_ablation.md"}, "stage all three stage53a files first")
    return dict(head=backend.cmd(["git", "rev-parse", "HEAD"], capture=True).strip(), fingerprint=backend.fingerprint())


def verify_compiled(config, records):
    require(set(config) == set(CAMERAS), "missing compiled camera report")
    for c, row in config.items():
        require(row["profile"] == "t2" and row["effective"]["INFERENCE_NUM_THREADS"] == 2 and row["effective"]["NUM_STREAMS"] == 1 and not row["property_errors"], f"{c}: incorrect compiled settings")
        require(row["model_sha256"] == records[REID]["sha256"], f"{c}: compiled Re-ID model hash differs from host file")


def candidate_dirs(root):
    return {p for p in root.iterdir() if p.is_dir()} if root.is_dir() else set()


def run(root, out, backend):
    records = inventory(root)
    fixed = validate_inputs(root, records)
    state = source_state(backend)
    require(backend.ENV == ENV, "existing integration environment settings changed")
    out.mkdir(parents=True, exist_ok=False)
    path = out / "matrix.json"
    m = dict(schema=1, scope=SCOPE, completed=False, started_utc=utc(),
             source=state, host=host_metadata(), inputs=records, env=ENV, plan=plan(), runs=[])
    atomic_json(path, m)
    old = {k: os.environ.get(k) for k in ENV}
    initial = None
    active = None
    try:
        os.environ.update(ENV)
        backend.verify_env()
        verify_network(backend)
        run_root = root / "results/adaptive_tracking"
        for step in m["plan"]:
            active = dict(step)
            require(source_state(backend) == state, "source changed during matrix")
            quick_check(root, records)
            backend.verify_env()
            network_before = verify_network(backend)
            backend.warm()
            before = backend.snapshots("t2", None)
            verify_compiled(before, records)
            if initial is None:
                initial = before
                m["compiled"] = initial
            require(before == initial, "container or compiled configuration changed between runs")
            previous = candidate_dirs(run_root)
            args = args_for(root, step["case"])
            active.update(started_utc=utc(), tracking_args=args)
            m["active_attempt"] = active
            atomic_json(path, m)
            print(f"=== Block {step['block']}/4, position {step['position']}: {step['case']} ===", flush=True)
            backend.cmd([sys.executable, "scripts/track_multicam_online.py", *args])
            new = candidate_dirs(run_root) - previous
            require(len(new) == 1, "expected exactly one fresh tracking run; do not automatically retry")
            r = new.pop()
            active["run"] = r.name
            atomic_json(path, m)
            s = load(r / "adaptive_summary.json")
            after = backend.snapshots("t2", None)
            network_after = verify_network(backend)
            backend.verify_env()
            require(before == after and source_state(backend) == state, "runtime/source changed during run")
            quick_check(root, records)
            config = dict(run=r.name, label=step["case"], env=ENV, cameras=after,
                          source_fingerprint=state["fingerprint"], policy_sha256=s["handoff_schedule"].get("policy_sha256"),
                          tracking_args=args, block=step["block"], position=step["position"],
                          network_before=network_before, network_after=network_after)
            require(not (r / "integration_config.json").exists(), "existing run config; refuse overwrite")
            atomic_json(r / "integration_config.json", config)
            # Existing raw-log, frame/GT, cache and source-reuse audits. A GT
            # loss does not fail this audit: it is an outcome, not exclusion.
            audited, _ = backend.examine(r, step["case"], *CASES[step["case"]], fixed, root / GT)
            require(audited["frame_keys"] == expected_frame_keys(fixed), "incomplete or unexpected processed frame range")
            active.update(completed_utc=utc())
            m["runs"].append(active)
            m.pop("active_attempt", None)
            active = None
            atomic_json(path, m)
        require(source_state(backend) == state, "source changed at matrix end")
        require(inventory(root) == records, "input content or metadata changed during matrix")
        m.update(completed=True, completed_utc=utc())
        atomic_json(path, m)
    except BaseException as exc:
        m["failure"] = dict(type=type(exc).__name__, message=str(exc), attempt=active, utc=utc())
        atomic_json(path, m)
        raise
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def summarize(values):
    values = [v for v in values if v is not None]
    if not values:
        return dict(n=0, mean=None, sd=None, median=None, min=None, max=None)
    require(all(math.isfinite(v) for v in values), "nonfinite metric")
    return dict(n=len(values), mean=statistics.mean(values),
                sd=statistics.stdev(values) if len(values) > 1 else None,
                median=statistics.median(values), min=min(values), max=max(values))


def row_for(step, r):
    c, a, g, cache = r["counts"], r["actual_costs"], r["fixed_gt"]["overall"], r["resource_cache"]
    ids = r["fixed_gt"]["first_assignment_status"]
    host_rtt = r["schedule"].get("source_host_rpc_latency", {})
    peer_rtt = r["schedule"].get("peer_http_rtt", {})
    row = dict(block=step["block"], position=step["position"], case=step["case"], run=step["run"],
               frames=r["frames"], adapter_wall_s=r["adapter_wall_s"], adapter_fps=r["adapter_fps"],
               host_rpc_mean_ms=host_rtt.get("mean_ms"), host_rpc_p95_ms=host_rtt.get("p95_ms"),
               peer_http_rtt_mean_ms=peer_rtt.get("mean_ms"), peer_http_rtt_p95_ms=peer_rtt.get("p95_ms"),
               groups=c["source_groups"], handoffs=c["attempts"], source_reid=c["source_reid_calls"],
               reuse_hits=a["source_embedding_reuse_hits"], target_reid=c["target_local_reid_calls"],
               total_reid=c["total_reid_calls"], http_body_bytes=c["http_body_bytes"],
               resource_fetches=cache["total_fetch_calls"], resource_hits=cache["hits"],
               transmissions=c["transmissions"], accepted=a["accepted"],
               float32=r["schedule"]["modes"].get("float32", 0), int8=r["schedule"]["modes"].get("int8", 0),
               jpeg=r["schedule"]["modes"].get("jpeg", 0), defer=r["schedule"]["modes"].get("defer", 0),
               match_attempts=c["match_attempts"], matched=c["matched"], unmatched=c["unmatched"],
               schedule_evaluated=r["schedule"]["evaluated"], skip_refresh=r["schedule"]["decisions"].get("skip_refresh", 0),
               predictive_share=r["schedule"]["decisions"].get("predictive_share", 0),
               fixed_opportunities=g["opportunities"], verified_first=g["verified_correct_first"],
               verified_any=g["verified_correct_any"], fixed_first_fraction=g["fixed_first_recovery_lower_bound"],
               fixed_any_fraction=g["fixed_any_recovery_lower_bound"], wrong_first=ids.get("wrong", 0),
               unknown_first=ids.get("unknown", 0), correct_first_assignments=ids.get("correct", 0))
    require(set(METRICS).issubset(row), "missing metric")
    return row


def identity_change(before, after, key):
    a = {(r["camera"], r["gt_id"]) for r in before if r[key]}
    b = {(r["camera"], r["gt_id"]) for r in after if r[key]}
    return dict(lost=sorted(a-b), gained=sorted(b-a), retained=sorted(a&b))


def csv_write(path, rows):
    require(rows, "no CSV rows")
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def analyze(root, matrix, out, backend):
    m = load(matrix / "matrix.json")
    require(m["schema"] == 1 and m["scope"] == SCOPE and m["completed"] is True and m["plan"] == plan() and m["env"] == ENV, "incomplete or incompatible matrix")
    require(len(m["runs"]) == len(plan()) and len({r["run"] for r in m["runs"]}) == len(plan()), "missing/duplicate run")
    # Full input hashes, not just filenames. Offline analysis never starts Docker.
    records = inventory(root)
    require(set(records) == set(m["inputs"]) and all(
        (r["sha256"], r["size"]) == (m["inputs"][k]["sha256"], m["inputs"][k]["size"]) for k, r in records.items()), "input bytes differ from matrix")
    fixed = validate_inputs(root, records)
    require(backend.fingerprint() == m["source"]["fingerprint"], "audit code/source differs from matrix fingerprint")
    verify_compiled(m["compiled"], records)
    rows, details, raw = [], {}, {}
    for step, expected in zip(m["runs"], plan()):
        require(all(step[k] == v for k, v in expected.items()), "matrix run order mismatch")
        name = step["run"]
        require(re.fullmatch(r"\d{8}_\d{6}", name) is not None, "invalid run name")
        r, detail = backend.examine(root / "results/adaptive_tracking" / name, step["case"], *CASES[step["case"]], fixed, root / GT)
        cfg = r["config"]
        require(cfg["block"] == step["block"] and cfg["position"] == step["position"] and cfg["tracking_args"] == step["tracking_args"] and cfg["source_fingerprint"] == m["source"]["fingerprint"] and cfg["cameras"] == m["compiled"], "run provenance mismatch")
        row = row_for(step, r)
        key = (step["block"], step["case"])
        raw[key] = r
        details[key] = detail
        rows.append(row)
    ref = raw[1, "A"]
    gates = dict(
        same_tracking=all(r["tracking_sha256"] == ref["tracking_sha256"] for r in raw.values()),
        same_frames=all(r["frame_keys"] == ref["frame_keys"] for r in raw.values()),
        full_expected_frames=all(r["frame_keys"] == expected_frame_keys(fixed) for r in raw.values()),
        same_target_workload=all(r["counts"]["target_local_reid_calls"] == ref["counts"]["target_local_reid_calls"] and r["counts"]["match_attempts"] == ref["counts"]["match_attempts"] for r in raw.values()),
        all_accepted_float32=all(r["schedule"]["modes"] == {"float32": r["counts"]["attempts"]} and r["schedule"]["outcomes"] == {"accepted": r["counts"]["attempts"]} for r in raw.values()),
        same_predictive_policy=len({r["config"]["policy_sha256"] for k, r in raw.items() if k[1] in ("C2", "D2")}) == 1,
    )
    by_key = {(r["block"], r["case"]): r for r in rows}
    aggregate = {c: {k: summarize([r[k] for r in rows if r["case"] == c]) for k in METRICS} for c in CASES}
    aggregate_rows = [dict(case=c, metric=k, **s) for c, metrics in aggregate.items() for k, s in metrics.items()]
    pairs, pair_rows, pair_summary = {}, [], []
    for a, b in PAIRS:
        name = a + "_to_" + b
        blocks = []
        for block in range(1, len(BLOCKS)+1):
            before, after = by_key[block, a], by_key[block, b]
            changes = {}
            for k in METRICS:
                x, y = before[k], after[k]
                changes[k] = dict(before=x, after=y, delta=y-x if x is not None and y is not None else None,
                                  reduction_fraction=(x-y)/x if x and y is not None else None)
                pair_rows.append(dict(comparison=name, block=block, metric=k, **changes[k]))
            blocks.append(dict(block=block, before_run=before["run"], after_run=after["run"], metrics=changes,
                               identities={k: identity_change(details[block, a], details[block, b], k) for k in ("correct_first", "correct_any")}))
        summaries = {}
        for k in METRICS:
            ds = [v["metrics"][k]["delta"] for v in blocks]
            rs = [v["metrics"][k]["reduction_fraction"] for v in blocks if v["metrics"][k]["reduction_fraction"] is not None]
            summaries[k] = dict(delta=summarize(ds), reduction_fraction=summarize(rs) if rs else None)
            ds_s = summaries[k]["delta"]
            rs_s = summaries[k]["reduction_fraction"]
            pair_summary.append(dict(comparison=name, metric=k, n=ds_s["n"], mean_delta=ds_s["mean"], sd_delta=ds_s["sd"],
                                     median_delta=ds_s["median"], min_delta=ds_s["min"], max_delta=ds_s["max"],
                                     n_reduction=rs_s["n"] if rs_s else 0, mean_reduction_fraction=rs_s["mean"] if rs_s else None,
                                     sd_reduction_fraction=rs_s["sd"] if rs_s else None))
        pairs[name] = dict(blocks=blocks, summaries=summaries)
    quality = all(not x["lost"] for p in pairs.values() for block in p["blocks"] for x in block["identities"].values())
    report = dict(schema=1, scope=SCOPE, matrix_sha256=hash_file(matrix/"matrix.json"), source=m["source"], host=m["host"],
                  n_runs=len(rows), design=BLOCKS, gates=gates, strict_comparability_pass=all(gates.values()),
                  verified_no_loss_all_pairs_all_blocks=quality, runs=rows, aggregate=aggregate, pairs=pairs,
                  notes=["A is already optimized (T2, source reuse, resource cache); this isolates camera selection and scheduling.",
                         "Four repeated executions of the same video, not four independent video samples. No significance/generalization claim.",
                         "A lower-bound GT recovery loss is retained as an outcome, not excluded. No-loss is descriptive, not an execution pass condition.",
                         "Frame/track/workload or all-Float32 differences weaken interpretation; never discard them or select only convenient runs.",
                         "Reduction fractions are paired per block, positive means lower metric; for recovery and FPS use signed absolute deltas instead.",
                         "Wall time is adapter_wall_s after preflight, not real-time frame deadline or network-only latency. Bytes are handoff HTTP body only.",
                         "RTT summaries are per-run means/P95, not pooled event quantiles; missing values are null and n reports available runs."])
    out.mkdir(parents=True, exist_ok=False)
    atomic_json(out / "repeated_ablation_summary.json", report)
    csv_write(out / "repeated_ablation_runs.csv", rows)
    csv_write(out / "repeated_ablation_aggregate.csv", aggregate_rows)
    csv_write(out / "repeated_ablation_pairs.csv", pair_rows)
    csv_write(out / "repeated_ablation_pair_summary.csv", pair_summary)
    print("Strict comparability:", report["strict_comparability_pass"])
    print("Verified no loss (descriptive):", quality)
    print("Saved:", out)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--preflight-only", action="store_true", help="hash inputs and verify frozen protocol; no Docker or tracking")
    modes.add_argument("--analyze-only", action="store_true", help="read completed matrix without Docker; use fresh --output")
    p.add_argument("--matrix", type=Path)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    if a.preflight_only:
        records = inventory(ROOT)
        fixed = validate_inputs(ROOT, records)
        print(json.dumps(dict(scope=SCOPE, fixed_opportunities=len(fixed["opportunities"]), blocks=BLOCKS, input_sha256={k:v["sha256"] for k,v in records.items()}), indent=2))
        print("[OK] Offline preflight; no Docker or tracking started")
        return
    if not a.matrix or not a.output:
        p.error("--matrix and --output are required unless --preflight-only")
    matrix, output = a.matrix.resolve(), a.output.resolve()
    if output.exists():
        p.error("--output already exists")
    # Import legacy live backend only for actual execution/audit.
    import run_integrated_validation as backend
    if not a.analyze_only:
        run(ROOT, matrix, backend)
    report = analyze(ROOT, matrix, output, backend)
    if not report["strict_comparability_pass"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
