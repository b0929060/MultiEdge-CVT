"""Stage 5.3d: source CPU quota / bandwidth awareness factorial study."""
from __future__ import annotations
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time

import run_repeated_ablation as base
import run_runtime_ablation as runtime
import run_network_ablation as n
from run_repeated_ablation import (require, load, atomic_json, utc, hash_file,
    inventory, validate_inputs, expected_frame_keys, quick_check, host_metadata,
    candidate_dirs, row_for, summarize, identity_change, csv_write, CAMERAS, GT, METRICS)

ROOT=Path(__file__).resolve().parents[1]
REFERENCE_SHA256="b617c88d3b478454c0293d0c41ec7bacb3cf88226f6e12880053ab841799e513"
SCOPE="source c007 CPU quota and configured-bandwidth awareness, fixed D2, S02 145-195 s development repetitions"
POLICY=n.POLICY
FILES=("scripts/run_cpu_ablation.py","scripts/smoke_test_cpu_ablation.py","docs/cpu_ablation.md")
ENV=n.ENV.copy()
QUOTAS={"C1":1.0,"C05":0.5,"C025":0.25}
CASES={f"{p}_{a}":dict(n.CASES["H_"+a],source_cpu_cores=q)
       for p,q in QUOTAS.items() for a in ("U","A")}
BLOCKS=(("C1_U","C1_A","C05_A","C05_U","C025_U","C025_A"),
        ("C025_A","C025_U","C05_U","C05_A","C1_A","C1_U"))
PAIRS=tuple((p+"_U",p+"_A") for p in QUOTAS)+tuple(
    (p+"_"+a,q+"_"+a) for a in ("U","A") for p,q in (("C1","C05"),("C1","C025"),("C05","C025")))
CPU_MAX="/sys/fs/cgroup/cpu.max"
MEMORY=512*1024*1024
STAT_KEYS=("usage_usec","nr_periods","nr_throttled","throttled_usec")
RESOURCE_EXTRA=("source_cpu_fresh_samples","source_cpu_mean_pct","source_cpu_max_pct",
    "source_cpu_at_enter","source_queue_at_high","source_freshness_missing",
    "receiver_freshness_missing","link_freshness_missing",
    "c007_usage_usec","c007_nr_periods","c007_nr_throttled","c007_throttled_usec",
    "c007_throttled_period_fraction","c006_usage_usec","c009_usage_usec")
EXTRA=n.EXTRA+RESOURCE_EXTRA

def network_case(case):
    return "H_A" if CASES[case]["aware"] else "H_U"

def plan():
    return [dict(block=i,position=j,case=c,**CASES[c]) for i,b in enumerate(BLOCKS,1) for j,c in enumerate(b,1)]


def reference(path,records,expected_sha=REFERENCE_SHA256):
    require(hash_file(path)==expected_sha,"wrong Stage 5.3c manifest SHA-256")
    m=load(path)
    require(m["completed"] is True and m["schema"]==1 and m["scope"]==n.SCOPE
            and m["plan"]==n.plan() and m["env"]==n.ENV and len(m["runs"])==12
            and len({r["run"] for r in m["runs"]})==12,"incomplete Stage 5.3c reference")
    require(runtime.bytes_equal(m["inputs"],records),"input bytes differ from Stage 5.3c")
    ref=m["restored_p3"]
    base.verify_compiled(ref,records)
    for row in ref.values():
        require(row["cgroup"][CPU_MAX]=="100000 100000","reference must be one core")
    for row,step in zip(m["runs"],n.plan()):
        require(all(row[k]==v for k,v in step.items()),"reference run order mismatch")
        n.verify_qdisc(row["network_before"],step["case"])
        n.verify_qdisc(row["network_after"],step["case"])
        runtime.verify_compiled(row["compiled"],"P3",ref,records)
    n.verify_qdisc(m["restored_network"])
    return m,ref


def source_state(backend):
    state=n.source_state(backend)
    require(set(backend.cmd(["git","ls-files",*FILES],capture=True).splitlines())==set(FILES),"stage all three Stage 5.3d files")
    return state


def previous_fingerprint(root,backend):
    paths=backend.cmd(["git","ls-files","src","scripts","dashboard","Dockerfile",
       "docker-compose.yml","docker-compose.reid.yml","docker-compose.netem.yml","docker-compose.monitor.yml"],capture=True).splitlines()
    h=hashlib.sha256()
    for p in sorted(set(paths)-set(FILES)):
        h.update(p.encode("utf-8")+b"\0"+bytes.fromhex(hash_file(root/p)))
    return h.hexdigest()


expected_thresholds=n.expected_thresholds
route_comparison=n.route_comparison

def args_for(root,case):
    return n.args_for(root,network_case(case))

def quota_for(camera,quota):
    return quota if camera=="c007" else 1.0

def verify_compiled(config,quota,ref,records):
    modified=deepcopy(ref)
    for camera in CAMERAS:
        limit,period=map(int,config[camera]["cgroup"][CPU_MAX].split())
        require(period==100000 and limit==int(period*quota_for(camera,quota)),
                f"{camera}: effective cgroup quota mismatch")
        modified[camera]["cgroup"][CPU_MAX]=f"{limit} {period}"
    runtime.verify_compiled(config,"P3",modified,records)

def verify_resources(snapshots,quota):
    require(set(snapshots)==set(CAMERAS),"missing live resource snapshots")
    for camera,s in snapshots.items():
        q=quota_for(camera,quota)
        require(s["camera"]==camera and s["stale"] is False,"resource sample stale or wrong camera")
        require(s["process"]["configured_cpu_capacity_cores"]==q and
                s["container"]["cpu_quota_cores"]==q,f"{camera}: monitor quota mismatch")
        require(s["process"]["configured_memory_budget_bytes"]==MEMORY and
                s["container"]["memory_limit_bytes"]==MEMORY,f"{camera}: memory quota mismatch")

def resource_snapshots(backend):
    code="import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/resources',timeout=5).read().decode())"
    return {c:json.loads(backend.cmd(backend.COMPOSE+["exec","-T","edge-"+c,"python","-c",code],capture=True))
            for c in CAMERAS}

def parse_cpu_stat(raw):
    fields=dict(line.split() for line in raw.splitlines() if line.strip())
    require(all(k in fields for k in STAT_KEYS),"cpu.stat missing counters")
    result={k:int(fields[k]) for k in STAT_KEYS}
    require(all(v>=0 for v in result.values()),"negative cpu.stat counter")
    return result

def cpu_stats(backend):
    return {c:parse_cpu_stat(backend.cmd(backend.COMPOSE+["exec","-T","edge-"+c,"cat",
            "/sys/fs/cgroup/cpu.stat"],capture=True)) for c in CAMERAS}

def cpu_delta(before,after):
    require(set(before)==set(after)==set(CAMERAS),"missing cpu.stat camera")
    d={}
    for c in CAMERAS:
        d[c]={k:after[c][k]-before[c][k] for k in STAT_KEYS}
        require(all(type(v) is int and v>=0 for v in d[c].values()),"cpu.stat reset/invalid")
    return d

def decision_resources(rows,thresholds):
    handoffs=[r["result"]["decision"]["metrics"] for r in rows if r["kind"]=="handoff"]
    cpu=[m["source_cpu_capacity_pct"] for m in handoffs if m["source_fresh"] and m["source_cpu_capacity_pct"] is not None]
    require(all(type(v) in (int,float) and math.isfinite(v) and v>=0 for v in cpu),"invalid process CPU")
    return dict(source_cpu_fresh_samples=len(cpu),source_cpu_mean_pct=sum(cpu)/len(cpu) if cpu else None,
                source_cpu_max_pct=max(cpu) if cpu else None,
                source_cpu_at_enter=sum(v>=thresholds["source_cpu_enter_pct"] for v in cpu),
                source_queue_at_high=sum(bool(m["source_fresh"] and m["source_queue_depth"] is not None and
                    m["source_queue_depth"]>=thresholds["source_queue_high"]) for m in handoffs),
                **{f"{kind}_freshness_missing":sum(not m[kind+"_fresh"] for m in handoffs)
                   for kind in ("source","receiver","link")})

def examine(run,case,fixed,gt,backend,thresholds):
    from analyze_predictive_handoff import load as load_log
    from analyze_predictive_active import audit
    from analyze_performance import analyze as perf
    from compare_camera_selection import accounting
    from src.fixed_gt_opportunities import evaluate_fixed
    from src.predictive_handoff import CACHE_POLICY,active_policy_hash
    from src.resource_snapshot_cache import summarize_handoffs
    rows,start,s=load_log(run)
    p,a,sel=perf(run),audit(rows,start,s),accounting(run)
    spec=CASES[case]; m=start["handoff_schedule"]
    require(start["camera_selection"]["mode"]=="active" and m["mode"]=="predictive" and m["policy"]==CACHE_POLICY
            and m["model_compatible"] is True and m["model_sha256"]==fixed["model_sha256"] and m["policy_sha256"]==active_policy_hash(m),"wrong D2 configuration")
    require(start.get("source_reuse_enabled") is True and s.get("source_reuse_enabled") is True,"source reuse must remain ON")
    require(start.get("bandwidth_mbps")==s["adaptive_bandwidth_mbps"]==spec["policy_bandwidth_mbps"],"run bandwidth mismatch")
    require(start["benchmark"] is True and start["web_preview"] is False and p["host_profile"] is None and not (run/"edge_timing").exists() and not (run/"rpc_http.json").exists(),"wrong benchmark scope")
    cache=summarize_handoffs(rows,expected_enabled=False)
    require(cache["hits"]==0,"resource cache not disabled")
    info,routes=n.verify_decisions(rows,network_case(case),thresholds)
    resources=decision_resources(rows,thresholds)
    require(info["modes"]==a["modes"],"mode accounting mismatch")
    for k in ("attempts","http_body_bytes","source_reid_calls"):
        require(a["actual_costs"][k]==p["counts"][k]==sel["counts"][k],f"{k}: accounting mismatch")
    require(sum(info["bytes_by_mode"].values())==p["counts"]["http_body_bytes"],"mode bytes mismatch")
    require(a["actual_costs"]["source_embedding_reuse_hits"]==s["source_embedding_reuse_hits"],"reuse accounting mismatch")
    cfg=load(run/"integration_config.json")
    require(cfg["run"]==run.name and cfg["label"]==case and cfg["env"]==ENV and cfg["cpu_case"]==spec and cfg["policy_sha256"]==m["policy_sha256"],"wrong saved configuration")
    g,detail=evaluate_fixed(run,gt,n.fixed_for(fixed,network_case(case)))
    return dict(config=cfg,counts=p["counts"],actual_costs=a["actual_costs"],schedule=a,
                resource_cache=cache,adapter_wall_s=p["totals"]["adapter_wall_s"],adapter_fps=p["totals"]["frames_per_adapter_second"],
                frames=p["totals"]["processed_frames"],fixed_gt=g,tracking_sha256=hash_file(run/"tracking_results.csv"),
                frame_keys=backend.frame_keys(run),network_accounting=info,routes=routes,decision_resources=resources),detail


def recreate(backend,env,ref_cfg,records,root,quota,override=None):
    os.environ.update(env)
    compose=backend.COMPOSE.copy()
    if override is not None:
        atomic_json(override,{"services":{"edge-c007":{"cpus":quota}}})
        compose+=["-f",str(override)]
    backend.cmd(compose+["up","-d","--no-build","--force-recreate","--wait"])
    runtime.verify_env(backend,env)
    n.verify_policy(backend,root)
    n.network(backend)
    backend.warm()
    compiled=backend.snapshots("t2",None)
    verify_compiled(compiled,quota,ref_cfg,records)
    return compiled

def run(root,out,ref_path,backend,auditor=examine,expected_sha=REFERENCE_SHA256,wait=time.sleep,threshold_reader=expected_thresholds):
    records=inventory(root); fixed=validate_inputs(root,records)
    ref,ref_cfg=reference(ref_path,records,expected_sha)
    state=source_state(backend)
    require(previous_fingerprint(root,backend)==ref["source"]["fingerprint"],"previous source differs from Stage 5.3c")
    thresholds=threshold_reader(root); policy_hash=hash_file(root/POLICY)
    require(ref["thresholds"]==thresholds and ref["policy_config_sha256"]==policy_hash,"policy differs from Stage 5.3c")
    out.mkdir(parents=True,exist_ok=False); path=out/"matrix.json"
    m=dict(schema=1,scope=SCOPE,completed=False,started_utc=utc(),source=state,host=host_metadata(),inputs=records,
           reference_sha256=expected_sha,policy_config_sha256=policy_hash,thresholds=thresholds,env=ENV,plan=plan(),runs=[])
    atomic_json(path,m)
    old={k:os.environ.get(k) for k in ENV}; active=None; shaping=False; ids=set()
    try:
        n.network(backend) # intentional clean starting point, never overwrite unrelated discipline
        run_root=root/"results/adaptive_tracking"
        for step in m["plan"]:
            case=step["case"];active=dict(step,started_utc=utc())
            m["active_attempt"]=active;atomic_json(path,m)
            require(source_state(backend)==state and hash_file(root/POLICY)==policy_hash,"source or policy changed")
            quick_check(root,records)
            print(f"=== Block {step['block']}/2 position {step['position']}: {case} ===",flush=True)
            quota=step["source_cpu_cores"]
            before=recreate(backend,ENV,ref_cfg,records,root,quota,out/"cpu_override.json")
            current={x["container_id"] for x in before.values()}
            require(len(current)==3 and not current&ids,"container reused")
            ids.update(current)
            shaping=True # clean up even if set command partially succeeds
            active["shape_output"]=n.shape(backend,network_case(case))
            atomic_json(path,m)
            wait(5) # allow peer monitor to sample new profile before tracking
            active.update(probe=n.probe(backend),network_before=n.network(backend,network_case(case)),compiled=before,tracking_args=args_for(root,case))
            active["resources_before"]=resource_snapshots(backend)
            verify_resources(active["resources_before"],quota)
            active["cpu_before"]=cpu_stats(backend)
            atomic_json(path,m)
            existing=candidate_dirs(run_root)
            backend.cmd([sys.executable,"scripts/track_multicam_online.py",*active["tracking_args"]])
            new=candidate_dirs(run_root)-existing
            require(len(new)==1,"expected exactly one fresh run; no automatic retry")
            r=new.pop();active["run"]=r.name;atomic_json(path,m)
            active["cpu_after"]=cpu_stats(backend)
            active["cpu_delta"]=cpu_delta(active["cpu_before"],active["cpu_after"])
            active["resources_after"]=resource_snapshots(backend)
            verify_resources(active["resources_after"],quota)
            s=load(r/"adaptive_summary.json")
            active["network_after"]=n.network(backend,network_case(case))
            after=backend.snapshots("t2",None)
            runtime.verify_env(backend,ENV)
            n.verify_policy(backend,root)
            require(before==after and source_state(backend)==state and hash_file(root/POLICY)==policy_hash,"runtime/source changed")
            quick_check(root,records)
            cfg=dict(run=r.name,label=case,cpu_case=CASES[case],env=ENV,cameras=after,
                     source_fingerprint=state["fingerprint"],policy_sha256=s["handoff_schedule"].get("policy_sha256"),
                     block=step["block"],position=step["position"],tracking_args=active["tracking_args"],
                     network_before=active["network_before"],network_after=active["network_after"],
                     probe=active["probe"],policy_config_sha256=policy_hash,
                     **{k:active[k] for k in ("resources_before","resources_after","cpu_before","cpu_after","cpu_delta")})
            require(not (r/"integration_config.json").exists(),"existing run configuration")
            atomic_json(r/"integration_config.json",cfg)
            audited,_=auditor(r,case,fixed,root/GT,backend,thresholds)
            require(audited["frame_keys"]==expected_frame_keys(fixed),"incomplete frames")
            # Clear explicitly before next recreation. On failure, keep containers/logs.
            backend.cmd([sys.executable,"scripts/network_emulation.py","clear","--edge","c007"])
            n.network(backend); shaping=False
            active["completed_utc"]=utc();m["runs"].append(active)
            m.pop("active_attempt",None);active=None;atomic_json(path,m)
        require(inventory(root)==records and source_state(backend)==state and hash_file(root/POLICY)==policy_hash
                and hash_file(ref_path)==expected_sha,"inputs/source/reference changed at end")
        # Restore prior P3 container settings, not merely the host variables.
        m["restored_p3"]=recreate(backend,runtime.env_for("P3"),ref_cfg,records,root,1.0)
        m["restored_network"]=n.network(backend)
        m["restored_resources"]=resource_snapshots(backend)
        verify_resources(m["restored_resources"],1.0)
        m.update(completed=True,completed_utc=utc());atomic_json(path,m)
    except BaseException as exc:
        m["failure"]=dict(type=type(exc).__name__,message=str(exc),attempt=active,utc=utc())
        if shaping:
            try:
                backend.cmd([sys.executable,"scripts/network_emulation.py","clear","--edge","c007"])
                m["cleanup_network"]=n.network(backend)
            except BaseException as cleanup:
                m["cleanup_error"]=str(cleanup)
        atomic_json(path,m);raise
    finally:
        for k,v in old.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v
        print("Host environment restored. On success P3/noqueue restored; on failure quota may remain restricted; inspect retained containers and manifest.",flush=True)


def cpu_row(step,r):
    row=n.network_row(step,r)
    row["source_cpu_cores"]=step["source_cpu_cores"]
    row.update(r["decision_resources"])
    d=step["cpu_delta"]
    row.update({"c007_"+k:d["c007"][k] for k in STAT_KEYS})
    row["c007_throttled_period_fraction"]=(d["c007"]["nr_throttled"]/d["c007"]["nr_periods"]
        if d["c007"]["nr_periods"] else None)
    for c in CAMERAS[1:]:row[c+"_usage_usec"]=d[c]["usage_usec"]
    return row

def analyze(root,matrix,out,ref_path,backend,auditor=examine,expected_sha=REFERENCE_SHA256,threshold_reader=expected_thresholds):
    m=load(matrix/"matrix.json")
    require(m["schema"]==1 and m["scope"]==SCOPE and m["completed"] is True and m["plan"]==plan()
            and m["reference_sha256"]==expected_sha and m["env"]==ENV,"incomplete/incompatible matrix")
    require(len(m["runs"])==len(plan()) and len({r["run"] for r in m["runs"]})==len(plan()),"missing/duplicate run")
    records=inventory(root);fixed=validate_inputs(root,records)
    ref,ref_cfg=reference(ref_path,records,expected_sha)
    require(runtime.bytes_equal(records,m["inputs"]),"inputs differ from matrix")
    require(previous_fingerprint(root,backend)==ref["source"]["fingerprint"] and backend.fingerprint()==m["source"]["fingerprint"],"source differs from experiment")
    thresholds=threshold_reader(root)
    require(thresholds==m["thresholds"]==ref["thresholds"] and hash_file(root/POLICY)==m["policy_config_sha256"]==ref["policy_config_sha256"],"policy config changed")
    n.verify_qdisc(m["restored_network"])
    verify_compiled(m["restored_p3"],1.0,ref_cfg,records)
    verify_resources(m["restored_resources"],1.0)
    rows=[]; details={}; raw={}; ids=set()
    for step,expected in zip(m["runs"],plan()):
        require(all(step[k]==v for k,v in expected.items()),"run order mismatch")
        name,case=step["run"],step["case"]
        require(re.fullmatch(r"\d{8}_\d{6}",name) is not None,"invalid run name")
        r,d=auditor(root/"results/adaptive_tracking"/name,case,fixed,root/GT,backend,thresholds)
        cfg=r["config"]
        require(cfg["block"]==step["block"] and cfg["position"]==step["position"] and cfg["env"]==ENV and cfg["cpu_case"]==CASES[case]
                and cfg["tracking_args"]==step["tracking_args"]==args_for(root,case) and cfg["cameras"]==step["compiled"]
                and cfg["source_fingerprint"]==m["source"]["fingerprint"] and cfg["policy_config_sha256"]==m["policy_config_sha256"]
                and all(cfg[k]==step[k] for k in ("network_before","network_after","probe","resources_before","resources_after","cpu_before","cpu_after","cpu_delta")),"run provenance mismatch")
        n.verify_qdisc(cfg["network_before"],network_case(case));n.verify_qdisc(cfg["network_after"],network_case(case))
        for k in ("resources_before","resources_after"):verify_resources(cfg[k],CASES[case]["source_cpu_cores"])
        require(cpu_delta(cfg["cpu_before"],cfg["cpu_after"])==cfg["cpu_delta"],"cpu.stat delta mismatch")
        require(all(re.search(rf"^{c}: success=3/3, failures=0$",cfg["probe"],re.M) for c in CAMERAS[1:]),"missing healthy pre-run probes")
        verify_compiled(cfg["cameras"],CASES[case]["source_cpu_cores"],ref_cfg,records)
        curr={v["container_id"] for v in cfg["cameras"].values()}
        require(len(curr)==3 and not curr&ids,"container reused");ids.update(curr)
        key=(step["block"],case);raw[key]=r;details[key]=d;rows.append(cpu_row(step,r))
    first=raw[1,"C1_U"]
    gates=dict(same_tracking=all(r["tracking_sha256"]==first["tracking_sha256"] for r in raw.values()),
               full_expected_frames=all(r["frame_keys"]==expected_frame_keys(fixed) for r in raw.values()),
               same_target_workload=all(r["counts"]["target_local_reid_calls"]==first["counts"]["target_local_reid_calls"] and r["counts"]["match_attempts"]==first["counts"]["match_attempts"] for r in raw.values()),
               same_predictive_policy=len({r["config"]["policy_sha256"] for r in raw.values()})==1,
               fixed_denominator=all(r["fixed_gt"]["overall"]["opportunities"]==len(fixed["opportunities"]) for r in raw.values()))
    metrics=METRICS+EXTRA
    by_key={(r["block"],r["case"]):r for r in rows}
    agg={c:{k:summarize([r[k] for r in rows if r["case"]==c]) for k in metrics} for c in CASES}
    pairs={};pair_rows=[];pair_summary=[];route_rows=[]
    for a,b in PAIRS:
        name=a+"_to_"+b; blocks=[]
        for i in range(1,len(BLOCKS)+1):
            x,y=by_key[i,a],by_key[i,b]; changes={}
            for k in metrics:
                u,v=x[k],y[k]
                changes[k]=dict(before=u,after=v,delta=v-u if u is not None and v is not None else None,
                                reduction_fraction=(u-v)/u if u and v is not None else None)
                pair_rows.append(dict(comparison=name,block=i,metric=k,**changes[k]))
            rc=route_comparison(raw[i,a]["routes"],raw[i,b]["routes"])
            route_rows.append(dict(comparison=name,block=i,**{k:v for k,v in rc.items() if k!="mode_transitions"},mode_transitions=json.dumps(rc["mode_transitions"],sort_keys=True)))
            blocks.append(dict(block=i,before_run=x["run"],after_run=y["run"],metrics=changes,common_route_costs=rc,
                               identities={k:identity_change(details[i,a],details[i,b],k) for k in ("correct_first","correct_any")}))
        summaries={}
        for k in metrics:
            ds=summarize([v["metrics"][k]["delta"] for v in blocks])
            rs=summarize([v["metrics"][k]["reduction_fraction"] for v in blocks])
            summaries[k]=dict(delta=ds,reduction_fraction=rs if rs["n"] else None)
            pair_summary.append(dict(comparison=name,metric=k,n=ds["n"],mean_delta=ds["mean"],sd_delta=ds["sd"],
                                median_delta=ds["median"],min_delta=ds["min"],max_delta=ds["max"],
                                n_reduction=rs["n"],mean_reduction_fraction=rs["mean"],sd_reduction_fraction=rs["sd"]))
        pairs[name]=dict(blocks=blocks,summaries=summaries)
    # Aware vs unknown at a given shaping setting is the primary contrast.
    quality=all(not ch["lost"] for p in QUOTAS for b in pairs[p+"_U_to_"+p+"_A"]["blocks"] for ch in b["identities"].values())
    report=dict(schema=1,scope=SCOPE,matrix_sha256=hash_file(matrix/"matrix.json"),reference_sha256=expected_sha,
                source=m["source"],host=m["host"],thresholds=thresholds,env=ENV,n_runs=len(rows),design=BLOCKS,cases=CASES,
                gates=gates,strict_comparability_pass=all(gates.values()),
                verified_no_loss_awareness_pairs_all_blocks=quality,
                runs=rows,aggregate=agg,pairs=pairs,
                observed_per_run=[dict(block=k[0],case=k[1],run=r["config"]["run"],decision_resources=r["decision_resources"],cpu_delta=r["config"]["cpu_delta"],**r["network_accounting"],
                                  fixed_gt=r["fixed_gt"],opportunities=details[k]) for k,r in raw.items()],
                notes=["Only c007 CPU quota changes; receivers fixed at one core, all 512 MiB; T2, source reuse ON, resource cache OFF, 30 Mbps c007 egress in all cases.",
                   "U means bandwidth unknown; A supplies configured 30 Mbps to policy. This tests awareness/eligibility, not forced JPEG.",
                   "CPU process percentage relative to assigned quota; decision metrics are sampled, repeated observations, not independent CPU measurements.",
                   "cpu.stat deltas cover container activity around tracking subprocess, including preflight, execution and exit; not adapter-only.",
                   "JPEG receiver calls count acknowledged JPEG events in addition to target local matching; no asserted total when unconfirmed.",
                   "JPEG may not occur even at 0.25 core; absence is a valid result. No thresholds or scheduler changed.",
                   "Same development interval, two repeats per setting; descriptive variation only. GT losses retained.",
                   "Logged body bytes exclude protocol headers and host relay; acceptance is delivery, not identity accuracy."])
    out.mkdir(parents=True,exist_ok=False)
    atomic_json(out/"cpu_ablation_summary.json",report)
    csv_write(out/"cpu_ablation_runs.csv",rows)
    csv_write(out/"cpu_ablation_aggregate.csv",[dict(case=c,metric=k,**v) for c,a in agg.items() for k,v in a.items()])
    csv_write(out/"cpu_ablation_pairs.csv",pair_rows)
    csv_write(out/"cpu_ablation_pair_summary.csv",pair_summary)
    csv_write(out/"cpu_ablation_common_routes.csv",route_rows)
    print("Strict workload comparability:",report["strict_comparability_pass"])
    print("Verified no loss in awareness pairs (descriptive):",quality)
    print("Saved:",out)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group();modes.add_argument("--preflight-only",action="store_true");modes.add_argument("--analyze-only",action="store_true")
    p.add_argument("--reference",type=Path,required=True);p.add_argument("--matrix",type=Path);p.add_argument("--output",type=Path)
    a=p.parse_args()
    ref=a.reference.resolve()
    if a.preflight_only:
        import run_integrated_validation as backend
        records=inventory(ROOT);fixed=validate_inputs(ROOT,records);previous,_=reference(ref,records)
        source_state(backend)
        require(previous_fingerprint(ROOT,backend)==previous["source"]["fingerprint"],"previous source differs from Stage 5.3c")
        thresholds=expected_thresholds(ROOT)
        require(thresholds==previous["thresholds"] and hash_file(ROOT/POLICY)==previous["policy_config_sha256"],"policy differs from Stage 5.3c")
        print(json.dumps(dict(reference_sha256=REFERENCE_SHA256,opportunities=len(fixed["opportunities"]),thresholds=thresholds,plan=plan()),indent=2))
        print("[OK] Offline CPU-ablation preflight; no Docker or tracking started")
        return
    if not a.matrix or not a.output:p.error("--matrix and --output required")
    if a.output.exists():p.error("--output already exists")
    import run_integrated_validation as backend
    matrix,out=a.matrix.resolve(),a.output.resolve()
    if not a.analyze_only:run(ROOT,matrix,ref,backend)
    r=analyze(ROOT,matrix,out,ref,backend)
    if not r["strict_comparability_pass"]:raise SystemExit(2)


if __name__=="__main__":main()
