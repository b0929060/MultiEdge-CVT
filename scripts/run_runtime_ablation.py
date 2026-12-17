"""Stage 5.3b: counterbalanced nested runtime optimization ablation, fixed D2."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import run_repeated_ablation as base
from run_repeated_ablation import (require, load, atomic_json, utc, hash_file,
    inventory, validate_inputs, expected_frame_keys, quick_check, verify_network,
    host_metadata, candidate_dirs, row_for, summarize, identity_change, csv_write,
    CAMERAS, REID, GT, METRICS)

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_SHA256 = "dfc0350b5772a78976c996150c3b2bb65477e7e9934cdfb09fcabb19a177a038"
SCOPE = "nested runtime ablation, fixed D2 active/predictive-cache-v2, normal network, repeated S02 145-195 s development interval; not independent holdout"
CASES = {
    "P0": ("auto", "0", "0"),
    "P1": ("auto", "1", "0"),
    "P2": ("auto", "1", "1"),
    "P3": ("t2", "1", "1"),
}
BLOCKS = (
    ("P0", "P1", "P3", "P2"),
    ("P2", "P3", "P1", "P0"),
    ("P3", "P0", "P2", "P1"),
    ("P1", "P2", "P0", "P3"),
)
PAIRS = (("P0", "P1"), ("P1", "P2"), ("P2", "P3"), ("P0", "P3"))
FILES = ("scripts/run_runtime_ablation.py", "scripts/smoke_test_runtime_ablation.py",
         "docs/runtime_ablation.md")


def env_for(case):
    ov, reuse, cache = CASES[case]
    return dict(base.ENV, MULTIEDGE_OV_PROFILE=ov, MULTIEDGE_SOURCE_REUSE=reuse,
                MULTIEDGE_RESOURCE_CACHE=cache)


def plan():
    return [dict(block=i, position=j, case=c, env=env_for(c))
            for i, b in enumerate(BLOCKS, 1) for j, c in enumerate(b, 1)]


def bytes_equal(a,b):
    return set(a) == set(b) and all(
        (a[k]["sha256"], a[k]["size"]) == (b[k]["sha256"], b[k]["size"]) for k in a)


def reference(path, inputs, expected_sha=REFERENCE_SHA256):
    require(hash_file(path) == expected_sha, "wrong Stage 5.3a reference manifest SHA-256")
    m = load(path)
    require(m["completed"] is True and m["schema"] == 1 and m["scope"] == base.SCOPE
            and m["plan"] == base.plan() and m["env"] == base.ENV
            and len(m["runs"]) == 16 and len({x["run"] for x in m["runs"]}) == 16,
            "incomplete or incompatible Stage 5.3a reference")
    require(bytes_equal(m["inputs"],inputs), "input contents differ from Stage 5.3a")
    base.verify_compiled(m["compiled"],inputs)
    return m


def source_state(backend):
    state = base.source_state(backend)
    tracked = set(backend.cmd(["git","ls-files",*FILES], capture=True).splitlines())
    require(tracked == set(FILES), "stage all three Stage 5.3b files first")
    return state


def previous_fingerprint(root, backend):
    # Exactly the Stage 5.3a fingerprint algorithm, excluding the two newly
    # introduced runtime-ablation scripts. Documents were never hashed.
    paths = backend.cmd(["git","ls-files","src","scripts","dashboard","Dockerfile",
                         "docker-compose.yml","docker-compose.reid.yml","docker-compose.netem.yml",
                         "docker-compose.monitor.yml"],capture=True).splitlines()
    h = hashlib.sha256()
    for p in sorted(set(paths)-set(FILES)):
        h.update(p.encode("utf-8")+b"\0"+bytes.fromhex(hash_file(root/p)))
    return h.hexdigest()


def verify_env(backend, env):
    keys = [k for k in env if k != "MULTIEDGE_SOURCE_REUSE"]
    require(all(os.environ.get(k) == v for k,v in env.items()), "unexpected host environment")
    for c in CAMERAS:
        vals = backend.cmd(backend.COMPOSE+["exec","-T","edge-"+c,"printenv",*keys],capture=True).splitlines()
        require(vals == [env[k] for k in keys], f"{c}: incorrect container environment")


# Allow OpenVINO's auto threading/stream and associated properties to differ
# from explicit T2. Require model, image, hardware constraints and numeric
# precision like Stage 5.3a. Retain every compiled property in the manifest.
INVARIANT = ("model_sha256","openvino_version","cpu_count","affinity","cgroup","image_id")
EFFECTIVE_INVARIANT = ("INFERENCE_PRECISION_HINT","PERFORMANCE_HINT","EXECUTION_MODE_HINT","EXECUTION_DEVICES")


def verify_compiled(config, case, ref, inputs):
    require(set(config) == set(CAMERAS),"missing compiled camera report")
    profile = CASES[case][0]
    for c,row in config.items():
        old = ref[c]
        require(row["profile"] == profile and not row["property_errors"], f"{c}: wrong profile or property error")
        require(row["model_sha256"] == inputs[REID]["sha256"], f"{c}: Re-ID model hash mismatch")
        require(all(row[k] == old[k] for k in INVARIANT), f"{c}: image/model/CPU resources differ from Stage 5.3a")
        e = row["effective"]
        require(all(e[k] == old["effective"][k] for k in EFFECTIVE_INVARIANT), f"{c}: numeric precision/device/hint differs")
        require(all(type(e[k]) is int and e[k] > 0 for k in ("INFERENCE_NUM_THREADS","NUM_STREAMS")), f"{c}: invalid effective threads/streams")
        if profile == "t2":
            require(row["requested"] == old["requested"] and e == old["effective"], f"{c}: T2 differs from Stage 5.3a")
        else:
            require(row["requested"] == {}, f"{c}: auto must have no explicit compile settings")
        require(isinstance(row["container_id"],str) and row["container_id"], f"{c}: missing container identity")


def stable_settings(config):
    # Recreated workers legitimately change container IDs and process IDs.
    return {c:{k:v for k,v in row.items() if k not in ("container_id","pid")} for c,row in config.items()}


def signature(rows):
    # Raw event video-time keys, never random run IDs or wall timings.
    schedule = [(r["frame_id"],r["local_id"],r["actual_gate"],r["decision"],r["candidate_targets"])
                for r in rows if r["kind"] == "predictive_handoff"]
    routes = [(r["frame_id"],r["local_id"],r["target"],r["result"]["decision"]["mode"],
               r["result"]["outcome"]) for r in rows if r["kind"] == "handoff"]
    return hashlib.sha256(json.dumps([schedule,routes],separators=(",",":"),sort_keys=True).encode()).hexdigest()


def examine(run, case, fixed, gt, backend):
    from analyze_predictive_handoff import load as load_log
    from analyze_predictive_active import audit
    from analyze_performance import analyze as perf_analyze
    from compare_camera_selection import accounting
    from src.fixed_gt_opportunities import evaluate_fixed
    from src.predictive_handoff import CACHE_POLICY, active_policy_hash
    from src.resource_snapshot_cache import summarize_handoffs
    rows,start,s = load_log(run)
    p = perf_analyze(run)
    a = audit(rows,start,s)
    sel = accounting(run)
    env = env_for(case)
    reuse = env["MULTIEDGE_SOURCE_REUSE"] == "1"
    cache_on = env["MULTIEDGE_RESOURCE_CACHE"] == "1"
    require(start["camera_selection"]["mode"]=="active" and start["handoff_schedule"]["mode"]=="predictive", "wrong D2 strategy")
    require(start.get("source_reuse_enabled") is reuse and s.get("source_reuse_enabled") is reuse, "reuse mode mismatch")
    require(start.get("bandwidth_mbps") is None and start.get("benchmark") is True and start.get("web_preview") is False, "wrong benchmark/preview/network configuration")
    require(p["host_profile"] is None and not (run/"edge_timing").exists() and not (run/"rpc_http.json").exists(), "instrumented run")
    m = start["handoff_schedule"]
    require(m["policy"] == CACHE_POLICY and m["model_compatible"] is True
            and m["model_sha256"] == fixed["model_sha256"] and m["policy_sha256"] == active_policy_hash(m), "wrong predictive model/policy")
    cache = summarize_handoffs(rows,expected_enabled=cache_on)
    cfg = load(run/"integration_config.json")
    require(cfg["run"] == run.name and cfg["label"] == case and cfg["env"] == env
            and cfg["policy_sha256"] == m["policy_sha256"], "configuration report mismatch")
    for k in ("attempts","http_body_bytes","source_reid_calls"):
        require(a["actual_costs"][k] == p["counts"][k] == sel["counts"][k], f"{k}: accounting mismatch")
    require(a["actual_costs"]["source_embedding_reuse_hits"] == s.get("source_embedding_reuse_hits",0), "reuse count mismatch")
    if not reuse:
        require(a["actual_costs"]["source_embedding_reuse_hits"] == 0, "unexpected OFF reuse hit")
    if not cache_on:
        require(cache["hits"] == 0, "unexpected OFF resource hit")
    g,detail = evaluate_fixed(run,gt,fixed)
    return dict(label=case,run=run.name,counts=p["counts"],actual_costs=a["actual_costs"],
        schedule=a,selection=sel,resource_cache=cache,adapter_wall_s=p["totals"]["adapter_wall_s"],
        adapter_fps=p["totals"]["frames_per_adapter_second"],frames=p["totals"]["processed_frames"],
        fixed_gt=g,config=cfg,tracking_sha256=hash_file(run/"tracking_results.csv"),
        frame_keys=backend.frame_keys(run),dispatch_signature=signature(rows)),detail


def run(root, out, ref_path, backend, auditor=examine, expected_sha=REFERENCE_SHA256):
    records = inventory(root)
    fixed = validate_inputs(root,records)
    ref = reference(ref_path,records,expected_sha)
    state = source_state(backend)
    require(previous_fingerprint(root,backend)==ref["source"]["fingerprint"],"pre-existing source differs from Stage 5.3a")
    out.mkdir(parents=True,exist_ok=False)
    path = out/"matrix.json"
    m = dict(schema=1,scope=SCOPE,completed=False,started_utc=utc(),
             source=state,host=host_metadata(),inputs=records,reference_sha256=expected_sha,
             plan=plan(),runs=[])
    atomic_json(path,m)
    old = {k:os.environ.get(k) for k in base.ENV}
    active = None
    previous_ids = {c:ref["compiled"][c]["container_id"] for c in CAMERAS}
    per_profile = {}
    try:
        # Fail closed if netem is already configured; the user must intentionally clear it.
        verify_network(backend)
        run_root = root/"results/adaptive_tracking"
        for step in m["plan"]:
            active = dict(step,started_utc=utc())
            m["active_attempt"] = active
            atomic_json(path,m)
            require(source_state(backend)==state,"source changed during matrix")
            quick_check(root,records)
            case,env = step["case"],step["env"]
            os.environ.update(env)
            print(f"=== Block {step['block']}/4, position {step['position']}: {case} {env} ===",flush=True)
            backend.cmd(backend.COMPOSE+["up","-d","--no-build","--force-recreate","--wait"])
            verify_env(backend,env)
            network_before = verify_network(backend)
            backend.warm()
            before = backend.snapshots(CASES[case][0],None)
            verify_compiled(before,case,ref["compiled"],records)
            require(all(before[c]["container_id"] != previous_ids[c] for c in CAMERAS), "container was not recreated")
            previous_ids = {c:before[c]["container_id"] for c in CAMERAS}
            profile = CASES[case][0]
            require(per_profile.setdefault(profile,stable_settings(before)) == stable_settings(before),"compiled settings changed within profile")
            previous = candidate_dirs(run_root)
            args = base.args_for(root,"D2")
            active["tracking_args"] = args
            active["compiled"] = before
            atomic_json(path,m)
            backend.cmd([sys.executable,"scripts/track_multicam_online.py",*args])
            fresh = candidate_dirs(run_root)-previous
            require(len(fresh)==1,"expected exactly one fresh run; no automatic retry")
            r = fresh.pop()
            active["run"] = r.name
            atomic_json(path,m)
            s = load(r/"adaptive_summary.json")
            after = backend.snapshots(profile,None)
            network_after = verify_network(backend)
            verify_env(backend,env)
            require(before==after and source_state(backend)==state,"runtime/source changed during run")
            quick_check(root,records)
            cfg = dict(run=r.name,label=case,env=env,cameras=after,
                       source_fingerprint=state["fingerprint"],policy_sha256=s["handoff_schedule"].get("policy_sha256"),
                       tracking_args=args,block=step["block"],position=step["position"],
                       network_before=network_before,network_after=network_after)
            require(not (r/"integration_config.json").exists(),"existing run config")
            atomic_json(r/"integration_config.json",cfg)
            audited,_ = auditor(r,case,fixed,root/GT,backend)
            require(audited["frame_keys"] == expected_frame_keys(fixed),"incomplete or unexpected frames")
            active["completed_utc"] = utc()
            m["runs"].append(active)
            m.pop("active_attempt",None)
            active = None
            atomic_json(path,m)
        require(source_state(backend)==state,"source changed at matrix end")
        require(inventory(root)==records,"input content or metadata changed during matrix")
        require(hash_file(ref_path)==expected_sha,"reference changed")
        m.update(completed=True,completed_utc=utc())
        atomic_json(path,m)
    except BaseException as exc:
        m["failure"] = dict(type=type(exc).__name__,message=str(exc),attempt=active,utc=utc())
        atomic_json(path,m)
        raise
    finally:
        for k,v in old.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
        print("Host environment restored; containers remain in last attempted configuration (P3 if completed).",flush=True)


def analyze(root,matrix,out,ref_path,backend,auditor=examine,expected_sha=REFERENCE_SHA256):
    m = load(matrix/"matrix.json")
    require(m["schema"]==1 and m["scope"]==SCOPE and m["completed"] is True and m["plan"]==plan()
            and m["reference_sha256"]==expected_sha,"incomplete/incompatible matrix")
    require(len(m["runs"])==16 and len({x["run"] for x in m["runs"]})==16,"missing/duplicate run")
    records = inventory(root)
    require(bytes_equal(records,m["inputs"]),"inputs differ from matrix")
    fixed = validate_inputs(root,records)
    ref = reference(ref_path,records,expected_sha)
    require(previous_fingerprint(root,backend)==ref["source"]["fingerprint"],"pre-existing source differs from Stage 5.3a")
    require(backend.fingerprint()==m["source"]["fingerprint"],"source differs from matrix")
    rows,details,raw = [],{},{}
    ids = set()
    profiles = {}
    for step,expected in zip(m["runs"],plan()):
        require(all(step[k]==v for k,v in expected.items()),"run order mismatch")
        name,case = step["run"],step["case"]
        require(re.fullmatch(r"\d{8}_\d{6}",name) is not None,"invalid run name")
        r,detail=auditor(root/"results/adaptive_tracking"/name,case,fixed,root/GT,backend)
        cfg=r["config"]
        require(cfg["block"]==step["block"] and cfg["position"]==step["position"] and cfg["env"]==step["env"]
                and cfg["tracking_args"]==step["tracking_args"]==base.args_for(root,"D2")
                and cfg["source_fingerprint"]==m["source"]["fingerprint"] and cfg["cameras"]==step["compiled"],"run provenance mismatch")
        verify_compiled(cfg["cameras"],case,ref["compiled"],records)
        current={v["container_id"] for v in cfg["cameras"].values()}
        require(len(current)==3 and not current & ids,"reused container in matrix")
        ids.update(current)
        profile=CASES[case][0]
        require(profiles.setdefault(profile,stable_settings(cfg["cameras"]))==stable_settings(cfg["cameras"]),"profile changed")
        key=(step["block"],case)
        raw[key],details[key]=r,detail
        rows.append(row_for(step,r))
    first=raw[1,"P0"]
    gates=dict(same_tracking=all(r["tracking_sha256"]==first["tracking_sha256"] for r in raw.values()),
        same_frames=all(r["frame_keys"]==first["frame_keys"] for r in raw.values()),
        full_expected_frames=all(r["frame_keys"]==expected_frame_keys(fixed) for r in raw.values()),
        same_target_workload=all(r["counts"]["target_local_reid_calls"]==first["counts"]["target_local_reid_calls"] and r["counts"]["match_attempts"]==first["counts"]["match_attempts"] for r in raw.values()),
        same_dispatch_schedule=all(r["dispatch_signature"]==first["dispatch_signature"] for r in raw.values()),
        same_http_body_bytes=all(r["counts"]["http_body_bytes"]==first["counts"]["http_body_bytes"] for r in raw.values()),
        all_accepted_float32=all(r["schedule"]["modes"]=={"float32":r["counts"]["attempts"]} and r["schedule"]["outcomes"]=={"accepted":r["counts"]["attempts"]} for r in raw.values()),
        same_predictive_policy=len({r["config"]["policy_sha256"] for r in raw.values()})==1)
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
    report=dict(schema=1,scope=SCOPE,matrix_sha256=hash_file(matrix/"matrix.json"),
        reference_sha256=expected_sha,source=m["source"],host=m["host"],n_runs=len(rows),
        design=BLOCKS,configurations={c:env_for(c) for c in CASES},compiled_profiles=profiles,
        gates=gates,strict_comparability_pass=all(gates.values()),
        verified_no_loss_all_pairs_all_blocks=quality,runs=rows,aggregate=aggregate,pairs=pairs,
        notes=["P0 is a D2 runtime baseline, not a broadcast/fixed baseline.",
               "P0 to P1 isolates source reuse, P1 to P2 adds resource cache with reuse already on, P2 to P3 adds T2. Not a full factorial.",
               "Four repeated executions per configuration on the same development interval, not independent scenes.",
               "Report GT recovery losses and gains; never discard them or use no-loss to filter runs.",
               "Wall time is after preflight; container recreation/warmup excluded; HTTP body bytes exclude headers and host relay.",
               "Positive reduction means lower metric, paired within block. Use signed deltas for FPS and recovery.",
               "Resource cache TTL/freshness can vary; hits are measured, not assumed. Keep-alive and diagnostics OFF."])
    out.mkdir(parents=True,exist_ok=False)
    atomic_json(out/"runtime_ablation_summary.json",report)
    csv_write(out/"runtime_ablation_runs.csv",rows)
    csv_write(out/"runtime_ablation_aggregate.csv",aggregate_rows)
    csv_write(out/"runtime_ablation_pairs.csv",pair_rows)
    csv_write(out/"runtime_ablation_pair_summary.csv",pair_summary)
    print("Strict comparability:",report["strict_comparability_pass"])
    print("Verified no loss (descriptive):",quality)
    print("Saved:",out)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--preflight-only",action="store_true")
    modes.add_argument("--analyze-only",action="store_true")
    p.add_argument("--reference",type=Path,required=True)
    p.add_argument("--matrix",type=Path)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    ref=a.reference.resolve()
    if a.preflight_only:
        inputs=inventory(ROOT)
        fixed=validate_inputs(ROOT,inputs)
        reference(ref,inputs)
        print(json.dumps(dict(reference_sha256=REFERENCE_SHA256,opportunities=len(fixed["opportunities"]),plan=plan()),indent=2))
        print("[OK] Reference and inputs verified offline; no Docker or tracking started")
        return
    if not a.matrix or not a.output:
        p.error("--matrix and --output required")
    if a.output.exists():
        p.error("--output already exists")
    import run_integrated_validation as backend
    matrix,out=a.matrix.resolve(),a.output.resolve()
    if not a.analyze_only:
        run(ROOT,matrix,ref,backend)
    report=analyze(ROOT,matrix,out,ref,backend)
    if not report["strict_comparability_pass"]:
        raise SystemExit(2)


if __name__=="__main__":
    main()
