"""Stage 5.3c: paired network-profile / configured-bandwidth awareness study."""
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
from run_repeated_ablation import (require, load, atomic_json, utc, hash_file,
    inventory, validate_inputs, expected_frame_keys, quick_check, host_metadata,
    candidate_dirs, row_for, summarize, identity_change, csv_write, CAMERAS, GT, METRICS)

ROOT=Path(__file__).resolve().parents[1]
REFERENCE_SHA256="86c650ded101e430891a4115ae5a95b6ae41452f24abf10a55389d1acc4038a4"
SCOPE="paired configured-bandwidth awareness, c007 egress netem, fixed D2, repeated S02 145-195 s development interval; not independent holdout"
POLICY="configs/sharing_policy.json"
FILES=("scripts/run_network_ablation.py","scripts/smoke_test_network_ablation.py","docs/network_ablation.md")
ENV=dict(runtime.env_for("P3"),MULTIEDGE_RESOURCE_CACHE="0")
PROFILES={"H":(30,0),"L":(2,0),"LD":(2,20)}  # rate Mbps, delay ms; no stochastic loss
CASES={f"{p}_{a}":dict(profile=p,aware=a=="A",rate_mbps=rate,delay_ms=delay,loss_pct=0,
                         policy_bandwidth_mbps=rate if a=="A" else None)
       for p,(rate,delay) in PROFILES.items() for a in ("U","A")}
BLOCKS=(("H_U","H_A","L_A","L_U","LD_U","LD_A"),
        ("LD_A","LD_U","L_U","L_A","H_A","H_U"))
PAIRS=tuple((p+"_U",p+"_A") for p in PROFILES) + (("H_U","L_U"),("H_A","L_A"),("L_U","LD_U"),("L_A","LD_A"))
EXTRA=("jpeg_receiver_reid","total_reid_including_jpeg","deferred","unconfirmed","accepted_fraction",
       "body_bytes_per_transmission","float32_bytes","int8_bytes","jpeg_bytes","monitor_error_attempts")


def plan():
    return [dict(block=i,position=j,case=c,**CASES[c]) for i,b in enumerate(BLOCKS,1) for j,c in enumerate(b,1)]


def reference(path,records,expected_sha=REFERENCE_SHA256):
    require(hash_file(path)==expected_sha,"wrong Stage 5.3b manifest SHA-256")
    m=load(path)
    require(m["completed"] is True and m["schema"]==1 and m["scope"]==runtime.SCOPE
            and m["plan"]==runtime.plan() and len(m["runs"])==16
            and len({r["run"] for r in m["runs"]})==16,"incomplete Stage 5.3b reference")
    require(runtime.bytes_equal(m["inputs"],records),"input bytes differ from Stage 5.3b")
    for run,step in zip(m["runs"],runtime.plan()):
        require(all(run[k]==v for k,v in step.items()),"reference run order mismatch")
    p3=[r["compiled"] for r in m["runs"] if r["case"]=="P3"]
    require(len(p3)==4 and all(runtime.stable_settings(x)==runtime.stable_settings(p3[0]) for x in p3),"inconsistent P3 reference")
    base.verify_compiled(p3[0],records)
    return m,p3[0]


def source_state(backend):
    state=runtime.source_state(backend)
    require(set(backend.cmd(["git","ls-files",*FILES],capture=True).splitlines())==set(FILES),"stage all three Stage 5.3c files")
    return state


def previous_fingerprint(root,backend):
    paths=backend.cmd(["git","ls-files","src","scripts","dashboard","Dockerfile",
       "docker-compose.yml","docker-compose.reid.yml","docker-compose.netem.yml","docker-compose.monitor.yml"],capture=True).splitlines()
    h=hashlib.sha256()
    for p in sorted(set(paths)-set(FILES)):
        h.update(p.encode("utf-8")+b"\0"+bytes.fromhex(hash_file(root/p)))
    return h.hexdigest()


def expected_thresholds(root):
    # Defaults are existing PolicyConfig defaults; actual config read from disk.
    sys.path.insert(0,str(root))
    from src.sharing_policy import PolicyConfig
    from dataclasses import asdict
    cfg=asdict(PolicyConfig.from_json(root/POLICY))
    require(PROFILES["L"][0]<=cfg["low_bandwidth_enter_mbps"] and
            PROFILES["H"][0]>cfg["low_bandwidth_exit_mbps"] and
            PROFILES["H"][0]>=cfg["jpeg_bandwidth_enter_mbps"],"network profiles do not straddle actual policy thresholds")
    return cfg


def fixed_for(fixed,case):
    # Only the bandwidth control differs; preserve all GT identities, boxes,
    # clocks, reference hashes and other parameters. Do not mutate original.
    ans=deepcopy(fixed)
    ans["parameters"]["adaptive_bandwidth_mbps"]=CASES[case]["policy_bandwidth_mbps"]
    return ans


def args_for(root,case):
    args=base.args_for(root,"D2")
    bw=CASES[case]["policy_bandwidth_mbps"]
    if bw is not None: args+=["--adaptive-bandwidth-mbps",str(bw)]
    return args


def root_lines(output):
    roots={}; current=None
    for line in output.splitlines():
        match=re.fullmatch(r"=== edge-(c00[679]) \(eth0 egress\) ===",line.strip())
        if match:
            current=match.group(1);require(current not in roots,"duplicate qdisc camera");roots[current]=[]
        elif line.strip().startswith("qdisc ") and " root " in line:
            require(current is not None,"qdisc missing camera")
            roots[current].append(line.strip())
    require(set(roots)==set(CAMERAS) and all(len(v)==1 for v in roots.values()),"missing/ambiguous root qdisc")
    return {k:v[0] for k,v in roots.items()}


def quantity(token,units):
    m=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([A-Za-z]+)",token)
    require(m is not None and m.group(2).lower() in units,"unexpected tc quantity: "+token)
    return float(m.group(1))*units[m.group(2).lower()]


def verify_qdisc(output,case=None):
    roots=root_lines(output)
    for c in CAMERAS:
        line=roots[c]
        if c!="c007" or case is None:
            require(line.startswith("qdisc noqueue "),f"{c}: expected noqueue, got {line}")
            continue
        spec=CASES[case]
        require(line.startswith("qdisc netem 10: root "),f"{c}: wrong netem handle/root")
        fields=line.split()
        require("rate" in fields and "limit" in fields and fields[fields.index("limit")+1]=="1000","unexpected rate/limit")
        rate=quantity(fields[fields.index("rate")+1],{"bit":1e-6,"kbit":.001,"mbit":1,"gbit":1000})
        delay=quantity(fields[fields.index("delay")+1],{"us":.001,"ms":1,"s":1000}) if "delay" in fields else 0
        loss=fields[fields.index("loss")+1] if "loss" in fields else "0%"
        require(math.isclose(rate,spec["rate_mbps"],rel_tol=1e-6) and math.isclose(delay,spec["delay_ms"],abs_tol=.001)
                and loss in ("0%","0.0%","0.000000%"),"netem rate/delay/loss differs from plan: "+line)
        # Newer iproute2 versions can display a kernel-assigned random seed
        # even when no stochastic impairment is enabled. It is metadata, not
        # packet loss, jitter or reordering. Keep the other impairment guards.
        if "seed" in fields:
            i=fields.index("seed")
            require(fields.count("seed")==1 and i+1<len(fields) and re.fullmatch(r"[0-9]+",fields[i+1]) is not None
                    and int(fields[i+1])<2**64,"invalid netem seed: "+line)
        extra=set(fields)&{"distribution","duplicate","corrupt","reorder","gap","slot","ecn","gemodel","state"}
        require(not extra,"unexpected netem option "+str(sorted(extra))+": "+line)
    return roots


def network(backend,case=None):
    output=backend.cmd([sys.executable,"scripts/network_emulation.py","show"],capture=True)
    try:
        verify_qdisc(output,case)
    except ValueError as exc:
        raise ValueError(f"{exc}\nRaw qdisc output:\n{output}") from exc
    return output


def shape(backend,case):
    q=CASES[case]
    return backend.cmd([sys.executable,"scripts/network_emulation.py","set","--edge","c007",
         "--delay-ms",str(q["delay_ms"]),"--rate-mbps",str(q["rate_mbps"]),"--loss-pct","0"],capture=True)


def netem_check(backend):
    """Fast actual-qdisc compatibility check; no tracking or recreation."""
    network(backend)  # require all interfaces initially unshaped
    for profile in PROFILES:
        case=profile+"_U"
        try:
            print(f"=== Checking {case}: {CASES[case]['rate_mbps']} Mbps, {CASES[case]['delay_ms']} ms ===",flush=True)
            print(shape(backend,case),flush=True)
            print(network(backend,case),flush=True)
        finally:
            backend.cmd([sys.executable,"scripts/network_emulation.py","clear","--edge","c007"])
            network(backend)
    print("[OK] All three netem profiles verified; noqueue restored; no tracking started",flush=True)


def probe(backend):
    out=backend.cmd([sys.executable,"scripts/network_emulation.py","probe","--source","c007","--count","3"],capture=True)
    require(all(re.search(rf"^{c}: success=3/3, failures=0$",out,re.M) for c in CAMERAS[1:]),"HTTP health probe failed before tracking")
    return out


def verify_policy(backend,root):
    cfg=load(root/POLICY)
    for c in CAMERAS:
        val=json.loads(backend.cmd(backend.COMPOSE+["exec","-T","edge-"+c,"cat","/app/"+POLICY],capture=True))
        require(val==cfg,f"{c}: policy configuration differs from host")


def verify_decisions(rows,case,thresholds):
    """Re-evaluate using audited *recorded* metrics, not new live snapshots."""
    from src.sharing_policy import Capabilities,PolicyConfig,decide_sharing
    expected=CASES[case]["policy_bandwidth_mbps"]
    previous={}; modes=Counter(); reasons=Counter(); bytes_by_mode=Counter()
    by_target={c:Counter() for c in CAMERAS[1:]}
    routes={}; jpeg_reid=monitor_errors=unconfirmed=deferred=0
    for r in rows:
        if r["kind"]!="handoff":continue
        v=r["result"]; d=v["decision"]; m=d["metrics"]; t=r["target"]; mode=d["mode"]
        require(v["bandwidth_source"]==("unknown" if expected is None else "configured_source_egress"),"bandwidth source mismatch")
        require(m["configured_bandwidth_mbps"]==(expected if m["link_fresh"] else None),"configured bandwidth evidence mismatch")
        require(d["thresholds"]==thresholds and d["previous_mode"]==previous.get(t),"decision thresholds/history mismatch")
        now=datetime.fromisoformat(d["decided_at_utc"])
        def snapshot(fresh,camera,**values):
            x=dict(camera=camera,**values)
            if fresh:x["sampled_at_utc"]=now.isoformat()
            return x
        s=snapshot(m["source_fresh"],m["source_camera"],process_cpu_capacity_percent=m["source_cpu_capacity_pct"],queue_depth=m["source_queue_depth"])
        remote=snapshot(m["receiver_fresh"],m["receiver_camera"],process_cpu_capacity_percent=m["receiver_cpu_capacity_pct"],
                        process_rss_budget_percent=m["receiver_memory_budget_pct"],queue_depth=m["receiver_queue_depth"])
        link=snapshot(m["link_fresh"],m["link_camera"],configured_bandwidth_mbps=m["configured_bandwidth_mbps"],
                      http_probe_latency_ms=m["http_probe_latency_ms"],http_healthy=m["http_healthy"])
        re_decision=decide_sharing(s,remote,link,capabilities=Capabilities(**d["capabilities"]),
                    config=PolicyConfig(**thresholds),previous_mode=previous.get(t),now=now)
        require(re_decision.mode==mode and re_decision.reason==d["reason"],"recorded policy decision inconsistent")
        outcome=v["outcome"]; tx=v.get("transmission")
        require(outcome in ("accepted","deferred","unconfirmed"),"unresolved delivery/error; never retry blindly")
        require((mode=="defer")== (outcome=="deferred") and (tx is None)==(outcome=="deferred"),"mode/outcome/transport inconsistency")
        if tx is not None:
            require(tx["mode"]==mode and tx["target_camera"]==t,"transport mode/target mismatch")
            ack=tx["response"]
            rr=ack.get("receiver_reid_ms")
            require(type(rr) in (int,float) and math.isfinite(rr) and rr>=0,"invalid receiver Re-ID timing")
            require(mode=="jpeg" or rr==0,"unexpected receiver inference")
            require(type(tx["payload_bytes"]) is int and tx["payload_bytes"]>0,"invalid handoff body bytes")
            bytes_by_mode[mode]+=tx["payload_bytes"]
            if outcome=="accepted":
                require(ack.get("accepted") is True and ack.get("camera")==t and ack.get("event_id")==tx["event_id"] and ack.get("mode")==mode,"ACK mismatch")
                previous[t]=mode
                jpeg_reid+=int(mode=="jpeg")
            else:
                unconfirmed+=1 # do not assert unknown receiver work
        else: deferred+=1
        monitor_errors+=int(bool(v["monitoring_errors"]))
        modes[mode]+=1; reasons[d["reason"]]+=1
        by_target[t]["attempts"]+=1;by_target[t][mode]+=1;by_target[t][outcome]+=1
        by_target[t]["body_bytes"]+=tx["payload_bytes"] if tx else 0
        key=(r["frame_id"],r["local_id"],t)
        require(key not in routes,"duplicate dispatch key")
        routes[key]=(mode,outcome,tx["payload_bytes"] if tx else 0)
    return dict(modes=dict(modes),reasons=dict(reasons),bytes_by_mode=dict(bytes_by_mode),per_target={k:dict(v) for k,v in by_target.items()},
                jpeg_receiver_reid=jpeg_reid,monitor_error_attempts=monitor_errors,unconfirmed=unconfirmed,deferred=deferred),routes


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
    info,routes=verify_decisions(rows,case,thresholds)
    require(info["modes"]==a["modes"],"mode accounting mismatch")
    for k in ("attempts","http_body_bytes","source_reid_calls"):
        require(a["actual_costs"][k]==p["counts"][k]==sel["counts"][k],f"{k}: accounting mismatch")
    require(sum(info["bytes_by_mode"].values())==p["counts"]["http_body_bytes"],"mode bytes mismatch")
    require(a["actual_costs"]["source_embedding_reuse_hits"]==s["source_embedding_reuse_hits"],"reuse accounting mismatch")
    cfg=load(run/"integration_config.json")
    require(cfg["run"]==run.name and cfg["label"]==case and cfg["env"]==ENV and cfg["network_case"]==spec and cfg["policy_sha256"]==m["policy_sha256"],"wrong saved configuration")
    g,detail=evaluate_fixed(run,gt,fixed_for(fixed,case))
    return dict(config=cfg,counts=p["counts"],actual_costs=a["actual_costs"],schedule=a,
                resource_cache=cache,adapter_wall_s=p["totals"]["adapter_wall_s"],adapter_fps=p["totals"]["frames_per_adapter_second"],
                frames=p["totals"]["processed_frames"],fixed_gt=g,tracking_sha256=hash_file(run/"tracking_results.csv"),
                frame_keys=backend.frame_keys(run),network_accounting=info,routes=routes),detail


def recreate(backend,env,ref_cfg,records,root):
    os.environ.update(env)
    backend.cmd(backend.COMPOSE+["up","-d","--no-build","--force-recreate","--wait"])
    runtime.verify_env(backend,env)
    verify_policy(backend,root)
    network(backend)
    backend.warm()
    compiled=backend.snapshots("t2",None)
    runtime.verify_compiled(compiled,"P3",ref_cfg,records)
    return compiled


def run(root,out,ref_path,backend,auditor=examine,expected_sha=REFERENCE_SHA256,wait=time.sleep,threshold_reader=expected_thresholds):
    records=inventory(root); fixed=validate_inputs(root,records)
    ref,ref_cfg=reference(ref_path,records,expected_sha)
    state=source_state(backend)
    require(previous_fingerprint(root,backend)==ref["source"]["fingerprint"],"previous source differs from Stage 5.3b")
    thresholds=threshold_reader(root); policy_hash=hash_file(root/POLICY)
    out.mkdir(parents=True,exist_ok=False); path=out/"matrix.json"
    m=dict(schema=1,scope=SCOPE,completed=False,started_utc=utc(),source=state,host=host_metadata(),inputs=records,
           reference_sha256=expected_sha,policy_config_sha256=policy_hash,thresholds=thresholds,env=ENV,plan=plan(),runs=[])
    atomic_json(path,m)
    old={k:os.environ.get(k) for k in ENV}; active=None; shaping=False; ids=set()
    try:
        network(backend) # intentional clean starting point, never overwrite unrelated discipline
        run_root=root/"results/adaptive_tracking"
        for step in m["plan"]:
            case=step["case"];active=dict(step,started_utc=utc())
            m["active_attempt"]=active;atomic_json(path,m)
            require(source_state(backend)==state and hash_file(root/POLICY)==policy_hash,"source or policy changed")
            quick_check(root,records)
            print(f"=== Block {step['block']}/2 position {step['position']}: {case} ===",flush=True)
            before=recreate(backend,ENV,ref_cfg,records,root)
            current={x["container_id"] for x in before.values()}
            require(len(current)==3 and not current&ids,"container reused")
            ids.update(current)
            shaping=True # clean up even if set command partially succeeds
            active["shape_output"]=shape(backend,case)
            atomic_json(path,m)
            wait(5) # allow peer monitor to sample new profile before tracking
            active.update(probe=probe(backend),network_before=network(backend,case),compiled=before,tracking_args=args_for(root,case))
            atomic_json(path,m)
            existing=candidate_dirs(run_root)
            backend.cmd([sys.executable,"scripts/track_multicam_online.py",*active["tracking_args"]])
            new=candidate_dirs(run_root)-existing
            require(len(new)==1,"expected exactly one fresh run; no automatic retry")
            r=new.pop();active["run"]=r.name;atomic_json(path,m)
            s=load(r/"adaptive_summary.json")
            active["network_after"]=network(backend,case)
            after=backend.snapshots("t2",None)
            runtime.verify_env(backend,ENV)
            verify_policy(backend,root)
            require(before==after and source_state(backend)==state and hash_file(root/POLICY)==policy_hash,"runtime/source changed")
            quick_check(root,records)
            cfg=dict(run=r.name,label=case,network_case=CASES[case],env=ENV,cameras=after,
                     source_fingerprint=state["fingerprint"],policy_sha256=s["handoff_schedule"].get("policy_sha256"),
                     block=step["block"],position=step["position"],tracking_args=active["tracking_args"],
                     network_before=active["network_before"],network_after=active["network_after"],
                     probe=active["probe"],policy_config_sha256=policy_hash)
            require(not (r/"integration_config.json").exists(),"existing run configuration")
            atomic_json(r/"integration_config.json",cfg)
            audited,_=auditor(r,case,fixed,root/GT,backend,thresholds)
            require(audited["frame_keys"]==expected_frame_keys(fixed),"incomplete frames")
            # Clear explicitly before next recreation. On failure, keep containers/logs.
            backend.cmd([sys.executable,"scripts/network_emulation.py","clear","--edge","c007"])
            network(backend); shaping=False
            active["completed_utc"]=utc();m["runs"].append(active)
            m.pop("active_attempt",None);active=None;atomic_json(path,m)
        require(inventory(root)==records and source_state(backend)==state and hash_file(root/POLICY)==policy_hash
                and hash_file(ref_path)==expected_sha,"inputs/source/reference changed at end")
        # Restore prior P3 container settings, not merely the host variables.
        m["restored_p3"]=recreate(backend,runtime.env_for("P3"),ref_cfg,records,root)
        m["restored_network"]=network(backend)
        m.update(completed=True,completed_utc=utc());atomic_json(path,m)
    except BaseException as exc:
        m["failure"]=dict(type=type(exc).__name__,message=str(exc),attempt=active,utc=utc())
        if shaping:
            try:
                backend.cmd([sys.executable,"scripts/network_emulation.py","clear","--edge","c007"])
                m["cleanup_network"]=network(backend)
            except BaseException as cleanup:
                m["cleanup_error"]=str(cleanup)
        atomic_json(path,m);raise
    finally:
        for k,v in old.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v
        print("Host environment restored. On success P3/noqueue restored; on failure inspect retained containers and manifest.",flush=True)


def network_row(step,r):
    row=row_for(step,r)
    c=r["network_accounting"]; n=row["transmissions"]; attempts=row["handoffs"]
    row.update(profile=step["profile"],aware=step["aware"],rate_mbps=step["rate_mbps"],delay_ms=step["delay_ms"],
               policy_bandwidth_mbps=step["policy_bandwidth_mbps"],jpeg_receiver_reid=c["jpeg_receiver_reid"],
               total_reid_including_jpeg=(row["total_reid"]+c["jpeg_receiver_reid"] if c["unconfirmed"]==0 else None),
               deferred=c["deferred"],unconfirmed=c["unconfirmed"],
               accepted_fraction=row["accepted"]/attempts if attempts else None,
               body_bytes_per_transmission=row["http_body_bytes"]/n if n else None,
               float32_bytes=c["bytes_by_mode"].get("float32",0),int8_bytes=c["bytes_by_mode"].get("int8",0),
               jpeg_bytes=c["bytes_by_mode"].get("jpeg",0),monitor_error_attempts=c["monitor_error_attempts"])
    return row


def route_comparison(a,b):
    # Absolute costs include both representation selection and ACK-mediated
    # scheduling changes. Common successful routes isolate observed body size.
    common=set(a)&set(b)
    accepted=[k for k in sorted(common) if a[k][1]==b[k][1]=="accepted"]
    x=sum(a[k][2] for k in accepted);y=sum(b[k][2] for k in accepted)
    transitions=Counter(a[k][0]+"_to_"+b[k][0] for k in accepted)
    return dict(same_route_set=set(a)==set(b),common_routes=len(common),before_only=len(set(a)-set(b)),
                after_only=len(set(b)-set(a)),common_accepted_routes=len(accepted),
                common_accepted_before_bytes=x,common_accepted_after_bytes=y,
                common_accepted_byte_reduction_fraction=(x-y)/x if x else None,
                mode_transitions=dict(transitions))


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
    require(thresholds==m["thresholds"] and hash_file(root/POLICY)==m["policy_config_sha256"],"policy config changed")
    verify_qdisc(m["restored_network"])
    runtime.verify_compiled(m["restored_p3"],"P3",ref_cfg,records)
    rows=[]; details={}; raw={}; ids=set()
    for step,expected in zip(m["runs"],plan()):
        require(all(step[k]==v for k,v in expected.items()),"run order mismatch")
        name,case=step["run"],step["case"]
        require(re.fullmatch(r"\d{8}_\d{6}",name) is not None,"invalid run name")
        r,d=auditor(root/"results/adaptive_tracking"/name,case,fixed,root/GT,backend,thresholds)
        cfg=r["config"]
        require(cfg["block"]==step["block"] and cfg["position"]==step["position"] and cfg["env"]==ENV and cfg["network_case"]==CASES[case]
                and cfg["tracking_args"]==step["tracking_args"]==args_for(root,case) and cfg["cameras"]==step["compiled"]
                and cfg["source_fingerprint"]==m["source"]["fingerprint"] and cfg["policy_config_sha256"]==m["policy_config_sha256"]
                and all(cfg[k]==step[k] for k in ("network_before","network_after","probe")),"run provenance mismatch")
        verify_qdisc(cfg["network_before"],case);verify_qdisc(cfg["network_after"],case)
        require(all(re.search(rf"^{c}: success=3/3, failures=0$",cfg["probe"],re.M) for c in CAMERAS[1:]),"missing healthy pre-run probes")
        runtime.verify_compiled(cfg["cameras"],"P3",ref_cfg,records)
        curr={v["container_id"] for v in cfg["cameras"].values()}
        require(len(curr)==3 and not curr&ids,"container reused");ids.update(curr)
        key=(step["block"],case);raw[key]=r;details[key]=d;rows.append(network_row(step,r))
    first=raw[1,"H_U"]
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
    quality=all(not ch["lost"] for p in PROFILES for b in pairs[p+"_U_to_"+p+"_A"]["blocks"] for ch in b["identities"].values())
    report=dict(schema=1,scope=SCOPE,matrix_sha256=hash_file(matrix/"matrix.json"),reference_sha256=expected_sha,
                source=m["source"],host=m["host"],thresholds=thresholds,env=ENV,n_runs=len(rows),design=BLOCKS,cases=CASES,
                gates=gates,strict_comparability_pass=all(gates.values()),
                verified_no_loss_awareness_pairs_all_blocks=quality,
                runs=rows,aggregate=agg,pairs=pairs,
                observed_per_run=[dict(block=k[0],case=k[1],run=r["config"]["run"],**r["network_accounting"],
                                  fixed_gt=r["fixed_gt"],opportunities=details[k]) for k,r in raw.items()],
                notes=["U supplies no bandwidth to existing policy, NOT a forced FLOAT32 mode. A supplies the exact configured netem egress cap, not measured capacity.",
                   "Only c007 eth0 egress restricted, including source peer traffic, TCP ACKs and health traffic; not symmetric link, not full wire-byte or RTT emulation.",
                   "Resource cache OFF in all cases (explicit bandwidth is ineligible anyway); T2 and source reuse ON. No policy/source changes.",
                   "Primary comparisons are U→A within each profile. H→L changes configured rate; L→LD adds 20 ms egress delay at fixed rate.",
                   "Accepted/deferred/unconfirmed and schedule differences are outcomes; never discard quality losses. Per-common-accepted route bytes separate representation costs from route changes.",
                   "JPEG receiver calls count acknowledged JPEG events, separate from target local match Re-ID. If unconfirmed exists, total including JPEG is not asserted.",
                   "Wall time after preflight; body bytes exclude HTTP headers/TCP/host relay and monitoring. RTT is not throughput/availability estimate.",
                   "Two repeated runs on same development clip; descriptive variation, not significance/generalization.",
                   "JPEG requires source overload/unavailable and healthy receiver budget; DEFER requires unsafe availability/health. Their absence in healthy runs is valid."])
    out.mkdir(parents=True,exist_ok=False)
    atomic_json(out/"network_ablation_summary.json",report)
    csv_write(out/"network_ablation_runs.csv",rows)
    csv_write(out/"network_ablation_aggregate.csv",[dict(case=c,metric=k,**v) for c,a in agg.items() for k,v in a.items()])
    csv_write(out/"network_ablation_pairs.csv",pair_rows)
    csv_write(out/"network_ablation_pair_summary.csv",pair_summary)
    csv_write(out/"network_ablation_common_routes.csv",route_rows)
    print("Strict workload comparability:",report["strict_comparability_pass"])
    print("Verified no loss in awareness pairs (descriptive):",quality)
    print("Saved:",out)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group();modes.add_argument("--preflight-only",action="store_true");modes.add_argument("--analyze-only",action="store_true")
    modes.add_argument("--netem-check-only",action="store_true",help="check all three real qdisc profiles and clear after each; no tracking")
    p.add_argument("--reference",type=Path);p.add_argument("--matrix",type=Path);p.add_argument("--output",type=Path)
    a=p.parse_args()
    if a.netem_check_only:
        import run_integrated_validation as backend
        netem_check(backend)
        return
    if not a.reference:p.error("--reference required unless --netem-check-only")
    ref=a.reference.resolve()
    if a.preflight_only:
        records=inventory(ROOT);fixed=validate_inputs(ROOT,records);reference(ref,records)
        print(json.dumps(dict(reference_sha256=REFERENCE_SHA256,opportunities=len(fixed["opportunities"]),thresholds=expected_thresholds(ROOT),plan=plan()),indent=2))
        print("[OK] Offline network preflight; no Docker or tracking started")
        return
    if not a.matrix or not a.output:p.error("--matrix and --output required")
    if a.output.exists():p.error("--output already exists")
    import run_integrated_validation as backend
    matrix,out=a.matrix.resolve(),a.output.resolve()
    if not a.analyze_only:run(ROOT,matrix,ref,backend)
    r=analyze(ROOT,matrix,out,ref,backend)
    if not r["strict_comparability_pass"]:raise SystemExit(2)


if __name__=="__main__":main()
