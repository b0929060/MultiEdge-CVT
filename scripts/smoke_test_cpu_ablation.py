"""CPU quota orchestration synthetic regression (no Docker/GPU)."""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import run_repeated_ablation as base
import run_runtime_ablation as rt
import run_network_ablation as n
import run_cpu_ablation as c
from smoke_test_repeated_ablation import fixture,check_reject
from smoke_test_network_ablation import Backend as NetworkBackend,qdisc,policy_row,fake_audit
from src.sharing_policy import PolicyConfig

class Backend(NetworkBackend):
    def __init__(self,root):
        super().__init__(root)
        self.quota=1.0
        self.bad_monitor=False
        self.bad_quota=False
        for x in self.ref_cfg.values():
            x["cgroup"]={c.CPU_MAX:"100000 100000"}

    def cmd(self,args,capture=False):
        if args[:2]==self.COMPOSE:
            if "up" in args:
                self.quota=1.0
                if "-f" in args:
                    self.quota=base.load(Path(args[args.index("-f")+1]))["services"]["edge-c007"]["cpus"]
            if "exec" in args:
                camera=args[args.index("exec")+2].removeprefix("edge-")
                q=c.quota_for(camera,self.quota)
                if args[-1]=="/sys/fs/cgroup/cpu.stat":
                    t=self.invocations*10
                    return f"usage_usec {t*100}\nnr_periods {t}\nnr_throttled {t//2}\nthrottled_usec {t*50}\n"
                if "python" in args:
                    return json.dumps(dict(camera=camera,stale=False,
                        process=dict(configured_cpu_capacity_cores=1.0 if self.bad_monitor else q,configured_memory_budget_bytes=c.MEMORY),
                        container=dict(cpu_quota_cores=q,memory_limit_bytes=c.MEMORY)))
        return super().cmd(args,capture)

    def snapshots(self,profile,env):
        cfg=super().snapshots(profile,env)
        q=1.0 if self.bad_quota else self.quota
        cfg["c007"]["cgroup"][c.CPU_MAX]=f"{int(q*100000)} 100000"
        return cfg

def make_ref(root,b,thresholds):
    ref=root/"reference.json"
    steps=[dict(step,run=f"20261216_{i:06}",compiled=deepcopy(b.ref_cfg),
                network_before=qdisc(step["case"]),network_after=qdisc(step["case"])) for i,step in enumerate(n.plan())]
    base.atomic_json(ref,dict(schema=1,scope=n.SCOPE,completed=True,plan=n.plan(),runs=steps,
        env=n.ENV,restored_p3=b.ref_cfg,restored_network=qdisc(),
        thresholds=thresholds,policy_config_sha256=base.hash_file(root/n.POLICY),
        source=dict(fingerprint=c.previous_fingerprint(root,b)),inputs=base.inventory(root)))
    return ref,base.hash_file(ref)

def audit(run,case,fixed,gt,b,thresholds):
    r,d=fake_audit(run,c.network_case(case),fixed,gt,b,thresholds)
    busy=c.CASES[case]["source_cpu_cores"]<1
    pr=policy_row(c.network_case(case),busy=busy)
    r["decision_resources"]=c.decision_resources([pr],thresholds)
    if busy and c.CASES[case]["aware"]:
        r["network_accounting"].update(modes={"jpeg":6},jpeg_receiver_reid=6,bytes_by_mode={"jpeg":1200})
        r["counts"]["http_body_bytes"]=1200
        r["schedule"]["modes"]={"jpeg":6}
        r["routes"]={k:("jpeg","accepted",200) for k in r["routes"]}
        d[1]["correct_first"]=False
    if b.drift and case=="C025_A":r["tracking_sha256"]="different"
    return r,d

def main():
    assert Counter(c.BLOCKS[0])==Counter(c.CASES.keys())
    assert c.BLOCKS[1]==tuple(reversed(c.BLOCKS[0]))
    cfg=asdict(PolicyConfig())
    assert c.decision_resources([policy_row("H_A",busy=True)],cfg)["source_cpu_at_enter"]==1
    assert c.decision_resources([policy_row("H_U")],cfg)["source_cpu_at_enter"]==0
    for k in ("H_A","H_U"):
        info,_=n.verify_decisions([policy_row(k,busy=True)],k,cfg)
        assert info["modes"]==({"jpeg":1} if k=="H_A" else {"float32":1})
    check_reject(lambda:c.parse_cpu_stat("usage_usec 4"),"missing counters")
    print("[PASS] balanced quota design, real policy and pressure accounting")
    old={k:os.environ.get(k) for k in c.ENV}
    with TemporaryDirectory() as tmp:
        root=Path(tmp);fixture(root)
        (root/c.POLICY).parent.mkdir(parents=True)
        (root/c.POLICY).write_text(json.dumps(cfg))
        b=Backend(root);ref,sha=make_ref(root,b,cfg)
        kw=dict(expected_sha=sha,wait=lambda x:None,threshold_reader=lambda x:cfg)
        matrix=root/"matrix"
        c.run(root,matrix,ref,b,audit,**kw)
        assert b.invocations==12 and b.recreates==13 and b.quota==1 and b.shaped is None
        assert b.last_env==rt.env_for("P3")
        assert {k:os.environ.get(k) for k in c.ENV}==old
        report=c.analyze(root,matrix,root/"analysis",ref,b,audit,sha,threshold_reader=lambda x:cfg)
        assert report["strict_comparability_pass"] and len(report["runs"])==12
        assert not report["verified_no_loss_awareness_pairs_all_blocks"]
        assert report["aggregate"]["C025_A"]["jpeg_receiver_reid"]["mean"]==6
        assert report["aggregate"]["C025_A"]["source_cpu_at_enter"]["mean"]==1
        assert report["aggregate"]["C025_A"]["c007_throttled_period_fraction"]["mean"]==.5
        b.drift=True
        report=c.analyze(root,matrix,root/"drift",ref,b,audit,sha,threshold_reader=lambda x:cfg)
        assert not report["strict_comparability_pass"]
        print("[PASS] all 12 runs, quota and resource verification, paired routes, CPU deltas, GT loss retained")
        b.bad_monitor=True
        check_reject(lambda:c.run(root,root/"bad_monitor",ref,b,audit,**kw),"monitor quota mismatch")
        assert b.invocations==14 and b.shaped is None
        b.bad_monitor=False;b.bad_quota=True
        check_reject(lambda:c.run(root,root/"bad_quota",ref,b,audit,**kw),"effective cgroup quota mismatch")
        assert not base.load(root/"bad_quota"/"matrix.json")["completed"]
        b.bad_quota=False;b.fail_on=b.invocations+1
        check_reject(lambda:c.run(root,root/"failure",ref,b,audit,**kw),"synthetic tracking error")
        failed=base.load(root/"failure"/"matrix.json")
        assert not failed["completed"] and "cleanup_network" in failed
        assert b.shaped is None and {k:os.environ.get(k) for k in c.ENV}==old
        print("[PASS] quota and monitor mismatch rejected; no retry; failure provenance saved")
    print("All CPU ablation smoke tests passed.")

if __name__=="__main__":main()
