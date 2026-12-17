"""Synthetic network orchestration plus real pure policy checks (no Docker/GPU)."""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import run_repeated_ablation as base
import run_runtime_ablation as rt
import run_network_ablation as n
from smoke_test_repeated_ablation import fixture,check_reject
from smoke_test_runtime_ablation import RuntimeBackend,audit as runtime_audit
from src.sharing_policy import PolicyConfig,Capabilities,decide_sharing


def qdisc(case=None):
    result=[]
    for c in base.CAMERAS:
        q="qdisc noqueue 0: root refcnt 2"
        if c=="c007" and case:
            spec=n.CASES[case]
            q=f'qdisc netem 10: root refcnt 2 limit 1000 delay {spec["delay_ms"]}ms rate {spec["rate_mbps"]}Mbit'
        result.append(f"=== edge-{c} (eth0 egress) ===\n{q}\n Sent 1024 bytes 2 pkt (dropped 0, overlimits 0 requeues 0)")
    return "\n".join(result)+"\n"


class Backend(RuntimeBackend):
    def __init__(self,root):
        super().__init__(root)
        self.shaped=None
        self.commands=[]
        self.bad_probe=False
        self.last_env=None
    def cmd(self,args,capture=False):
        if args[:2]==self.COMPOSE:
            if "up" in args:
                assert args[-5:]==["up","-d","--no-build","--force-recreate","--wait"]
                self.recreates+=1;self.shaped=None
                self.last_env={k:os.environ[k] for k in n.ENV}
                self.commands.append("recreate")
                return None
            if "cat" in args:
                return (self.root/n.POLICY).read_text()
        if "scripts/network_emulation.py" in args:
            action=args[2]
            if action=="show":return qdisc(self.shaped)
            if action=="set":
                assert self.shaped is None
                rate=int(args[args.index("--rate-mbps")+1]);delay=int(args[args.index("--delay-ms")+1])
                self.shaped=next(c for c,v in n.CASES.items() if v["rate_mbps"]==rate and v["delay_ms"]==delay)
                self.commands.append("shape")
                return qdisc(self.shaped)
            if action=="clear":
                self.shaped=None;self.commands.append("clear");return qdisc()
            if action=="probe":
                assert self.shaped
                if self.bad_probe:return "c006: success=2/3, failures=1\n"
                return "c006: success=3/3, failures=0\nc009: success=3/3, failures=0\n"
        if "scripts/track_multicam_online.py" in args:
            assert self.shaped and self.last_env==n.ENV
            self.invocations+=1
            if self.invocations==self.fail_on:raise RuntimeError("synthetic tracking error")
            name=f"20261217_{self.invocations:06}"
            run=self.root/"results/adaptive_tracking"/name
            run.mkdir(parents=True)
            (run/"adaptive_summary.json").write_text(json.dumps(dict(handoff_schedule=dict(policy_sha256="v2"))))
            self.commands.append("track");return None
        return super().cmd(args,capture)


def make_ref(root,b):
    ref=root/"reference.json"
    steps=[]
    for i,step in enumerate(rt.plan()):
        steps.append(dict(step,run=f"20261216_{i:06}",compiled=deepcopy(b.ref_cfg)))
    base.atomic_json(ref,dict(schema=1,scope=rt.SCOPE,completed=True,plan=rt.plan(),runs=steps,
        source=dict(fingerprint=n.previous_fingerprint(root,b)),inputs=base.inventory(root)))
    return ref,base.hash_file(ref)


def fake_audit(run,case,fixed,gt,b,thresholds):
    # Reuse the prior synthetic result generator, then exercise representation
    # accounting and real differences in accepted route sets / identities.
    r,d=runtime_audit(run,"P3" if case=="LD_A" else "P1",fixed,gt,b)
    aware=n.CASES[case]["aware"]; low=n.CASES[case]["rate_mbps"]<=2
    mode="int8" if aware and low else "float32"
    num=6; body=40 if mode=="int8" else 100
    r["counts"]["http_body_bytes"]=num*body
    r["schedule"]["modes"]={mode:num}
    r["network_accounting"]=dict(modes={mode:num},reasons={"test":num},bytes_by_mode={mode:num*body},per_target={},
        jpeg_receiver_reid=0,monitor_error_attempts=0,deferred=0,unconfirmed=0)
    r["routes"]={(i,1,"c009"):(mode,"accepted",body) for i in range(num)}
    if case=="LD_A":r["routes"][(999,1,"c009")]=r["routes"].pop((0,1,"c009"))
    if b.drift and case=="LD_A":r["tracking_sha256"]="changed"
    return r,d


def policy_row(case,*,busy=False,healthy=True,target="c006",prev=None,frame=1):
    t=datetime(2026,12,17,tzinfo=timezone.utc)
    base_snap=dict(sampled_at_utc=t.isoformat())
    s=dict(base_snap,camera="c007",process_cpu_capacity_percent=95 if busy else 20,queue_depth=0)
    rec=dict(base_snap,camera=target,process_cpu_capacity_percent=10,process_rss_budget_percent=15,queue_depth=0)
    l=dict(base_snap,camera=target,configured_bandwidth_mbps=n.CASES[case]["policy_bandwidth_mbps"],
           http_probe_latency_ms=5,http_healthy=healthy)
    d=decide_sharing(s,rec,l,capabilities=Capabilities(True,True,True),previous_mode=prev,now=t).as_dict()
    mode=d["mode"]
    tx=None if mode=="defer" else dict(mode=mode,target_camera=target,event_id=f"e{frame}",payload_bytes=100,
        response=dict(mode=mode,event_id=f"e{frame}",camera=target,accepted=True,receiver_reid_ms=5. if mode=="jpeg" else 0.))
    return dict(kind="handoff",frame_id=frame,local_id=1,target=target,result=dict(
        bandwidth_source="configured_source_egress" if n.CASES[case]["aware"] else "unknown",
        decision=d,outcome="accepted" if tx else "deferred",transmission=tx,monitoring_errors=[]))


def main():
    assert Counter(n.BLOCKS[0])==Counter(n.CASES.keys()) and n.BLOCKS[1]==tuple(reversed(n.BLOCKS[0]))
    for case in n.CASES:n.verify_qdisc(qdisc(case),case)
    n.verify_qdisc(qdisc())
    check_reject(lambda:n.verify_qdisc(qdisc("L_A"),"LD_A"),"netem rate/delay/loss")
    check_reject(lambda:n.verify_qdisc(qdisc("H_A").replace("rate 30Mbit","rate 30Mbit loss 1%"),"H_A"),"netem rate/delay/loss")
    check_reject(lambda:n.verify_qdisc(qdisc("H_A").replace("rate 30Mbit","rate 30Mbit reorder 1%"),"H_A"),"unexpected netem")
    n.verify_qdisc(qdisc("L_A").replace("2Mbit","2000Kbit"),"L_A")
    # Newer iproute2 can emit a seed even for deterministic shaping.
    for case in n.CASES:
        rate=n.CASES[case]["rate_mbps"]
        raw=qdisc(case).replace(f"rate {rate}Mbit",f"rate {rate}Mbit seed 18446744073709551615")
        n.verify_qdisc(raw,case)
    check_reject(lambda:n.verify_qdisc(qdisc("L_A").replace("2Mbit","2Mbit seed 42 reorder 1%"),"L_A"),"unexpected netem")
    check_reject(lambda:n.verify_qdisc(qdisc("L_A").replace("2Mbit","2Mbit seed"),"L_A"),"invalid netem seed")
    check_reject(lambda:n.verify_qdisc(qdisc("L_A").replace("2Mbit","2Mbit seed abc"),"L_A"),"invalid netem seed")
    print("[PASS] balanced pair order and qdisc unit/shape validation")
    cfg=asdict(PolicyConfig())
    for case,kw,mode in [("L_A",{},"int8"),("L_U",{},"float32"),("H_A",{"busy":True},"jpeg"),("H_A",{"healthy":False},"defer")]:
        row=policy_row(case,**kw);r,_=n.verify_decisions([row],case,cfg)
        assert r["modes"]=={mode:1}
        assert r["jpeg_receiver_reid"]==int(mode=="jpeg")
    rows=[policy_row("L_A"),policy_row("L_A",prev="int8",frame=2)]
    n.verify_decisions(rows,"L_A",cfg)
    rows[-1]["result"]["decision"]["previous_mode"]="float32"
    check_reject(lambda:n.verify_decisions(rows,"L_A",cfg),"thresholds/history")
    row=policy_row("L_A");row["result"]["decision"]["metrics"]["configured_bandwidth_mbps"]=30
    check_reject(lambda:n.verify_decisions([row],"L_A",cfg),"bandwidth evidence")
    print("[PASS] real pure policy: Float32, Int8, JPEG, Defer; evidence and history guards")
    old={k:os.environ.get(k) for k in n.ENV}
    with TemporaryDirectory() as tmp:
        root=Path(tmp);fixture(root)
        (root/n.POLICY).parent.mkdir(parents=True)
        (root/n.POLICY).write_text(json.dumps(cfg))
        b=Backend(root);ref,sha=make_ref(root,b)
        n.netem_check(b)
        assert b.shaped is None and b.invocations==0 and b.recreates==0 and b.commands.count("clear")==3
        b.commands.clear()
        f=base.validate_inputs(root,base.inventory(root))
        f2=n.fixed_for(f,"L_A")
        assert f2["parameters"]["adaptive_bandwidth_mbps"]==2 and f["parameters"]["adaptive_bandwidth_mbps"] is None and f2["opportunities"]==f["opportunities"]
        check_reject(lambda:n.reference(ref,base.inventory(root)),"wrong Stage 5.3b")
        m=root/"matrix"
        n.run(root,m,ref,b,fake_audit,sha,wait=lambda x:None,threshold_reader=lambda x:cfg)
        assert b.invocations==12 and b.recreates==13 and b.commands.count("clear")==12
        assert b.shaped is None and b.last_env==rt.env_for("P3") and {k:os.environ.get(k) for k in n.ENV}==old
        report=n.analyze(root,m,root/"analysis",ref,b,fake_audit,sha,threshold_reader=lambda x:cfg)
        assert report["strict_comparability_pass"] and not report["verified_no_loss_awareness_pairs_all_blocks"]
        assert report["pairs"]["L_U_to_L_A"]["summaries"]["http_body_bytes"]["reduction_fraction"]["mean"]==.6
        assert not report["pairs"]["LD_U_to_LD_A"]["blocks"][0]["common_route_costs"]["same_route_set"]
        b.drift=True
        report=n.analyze(root,m,root/"drift",ref,b,fake_audit,sha,threshold_reader=lambda x:cfg)
        assert not report["strict_comparability_pass"]
        print("[PASS] 12 runs, per-pair bytes/GT, changed routes retained, deployment restored")
        b.fail_on=13
        check_reject(lambda:n.run(root,root/"failure",ref,b,fake_audit,sha,wait=lambda x:None,threshold_reader=lambda x:cfg),"synthetic tracking error")
        failed=base.load(root/"failure"/"matrix.json")
        assert not failed["completed"] and "cleanup_network" in failed and b.invocations==13 and b.shaped is None
        assert {k:os.environ.get(k) for k in n.ENV}==old
        print("[PASS] no retry; failure recorded, netem and environment cleaned")
    print("All network ablation smoke tests passed.")


if __name__=="__main__":main()
