"""Synthetic, dependency-free regression tests; no actual Docker/GPU timing."""
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import run_repeated_ablation as base
from smoke_test_repeated_ablation import fixture, Backend, check_reject
import run_runtime_ablation as r


class RuntimeBackend(Backend):
    COMPOSE=["docker","compose"]
    def __init__(self,root):
        super().__init__(root)
        self.recreates=0
        self.drift=False
        self.bad_image=False
        self.last_case=None
        self.ref_cfg={}
        for c in base.CAMERAS:
            self.ref_cfg[c]=dict(schema=1,profile="t2",requested=dict(INFERENCE_NUM_THREADS=2,NUM_STREAMS=1),
                effective=dict(INFERENCE_NUM_THREADS=2,NUM_STREAMS=1,INFERENCE_PRECISION_HINT="float32",
                               PERFORMANCE_HINT="LATENCY",EXECUTION_MODE_HINT="PERFORMANCE",EXECUTION_DEVICES="CPU"),
                property_errors={},model_sha256=base.hash_file(root/base.REID),openvino_version="test",
                cpu_count=16,affinity=list(range(16)),cgroup={"cpu.max":"100000 100000"},
                container_id="old-"+c,image_id="image-"+c,pid=7)
    def cmd(self,args,capture=False):
        if args[:3] == ["git","ls-files","src"]:
            return ""  # no pre-existing source files in the synthetic fixture
        if args[:2] == self.COMPOSE:
            if "up" in args:
                assert args[-5:]==["up","-d","--no-build","--force-recreate","--wait"]
                self.recreates+=1
                self.last_case=next(c for c in r.CASES if all(os.environ[k]==v for k,v in r.env_for(c).items()))
                return None
            if "printenv" in args:
                return "\n".join(os.environ[k] for k in args[args.index("printenv")+1:])
        if "scripts/track_multicam_online.py" in args:
            self.invocations+=1
            assert self.recreates==self.invocations
            assert args[2:]==base.args_for(self.root,"D2")
            if self.invocations==self.fail_on:
                raise RuntimeError("synthetic tracking error")
            run=self.root/"results/adaptive_tracking"/f"20261217_{self.invocations:06}"
            run.mkdir(parents=True)
            (run/"adaptive_summary.json").write_text(json.dumps(dict(handoff_schedule=dict(policy_sha256="v2"))))
            return None
        return super().cmd(args,capture)
    def snapshots(self,profile,env):
        config=deepcopy(self.ref_cfg)
        for c,row in config.items():
            row.update(container_id=f"{self.recreates}-{c}",profile=profile)
            if profile=="auto":
                row["requested"]={}
                row["effective"]["INFERENCE_NUM_THREADS"]=8
            if self.bad_image:
                row["image_id"]="wrong"
        return config


def audit(run,case,fixed,gt,backend):
    cfg=base.load(run/"integration_config.json")
    reuse=cfg["env"]["MULTIEDGE_SOURCE_REUSE"]=="1"
    cache=cfg["env"]["MULTIEDGE_RESOURCE_CACHE"]=="1"
    n=6
    calls=3 if reuse else n
    saved=3 if cache else 0
    first=1 if case=="P3" else 2
    detail=[dict(camera="c006",gt_id=1,correct_first=True,correct_any=True),
            dict(camera="c009",gt_id=2,correct_first=first==2,correct_any=True)]
    result=dict(config=cfg,counts=dict(source_groups=3,attempts=n,source_reid_calls=calls,
        target_local_reid_calls=2,total_reid_calls=calls+2,match_attempts=2,matched=2,unmatched=0,
        http_body_bytes=n*100,transmissions=n),actual_costs=dict(source_embedding_reuse_hits=n-calls,accepted=n),
        fixed_gt=dict(overall=dict(opportunities=2,verified_correct_first=first,verified_correct_any=2,
        fixed_first_recovery_lower_bound=first/2,fixed_any_recovery_lower_bound=1),
        first_assignment_status=dict(correct=first,wrong=2-first)),
        resource_cache=dict(total_fetch_calls=2*n-saved,hits=saved),
        schedule=dict(modes={"float32":n},outcomes={"accepted":n},evaluated=10,decisions={"skip_refresh":3}),
        frames=len(base.expected_frame_keys(fixed)),adapter_wall_s=100-5*list(r.CASES).index(case),
        adapter_fps=15,tracking_sha256="same",frame_keys=base.expected_frame_keys(fixed),
        dispatch_signature="drift" if backend.drift and case=="P3" else "same")
    return result,detail


def make_ref(root,backend):
    path=root/"reference.json"
    base.atomic_json(path,dict(schema=1,scope=base.SCOPE,completed=True,plan=base.plan(),env=base.ENV,
        runs=[dict(run=f"20261216_{i:06}") for i in range(16)],source=dict(fingerprint=r.previous_fingerprint(root,backend)),inputs=base.inventory(root),compiled=backend.ref_cfg))
    return path,base.hash_file(path)


def main():
    assert all(Counter(b)==Counter(r.CASES.keys()) for b in r.BLOCKS)
    assert all(len({b[i] for b in r.BLOCKS})==4 for i in range(4))
    pairs=[p for b in r.BLOCKS for p in zip(b,b[1:])]
    assert len(pairs)==len(set(pairs))==12 and r.BLOCKS[-1][-1]=="P3"
    print("[PASS] counterbalance and P3 final state")
    old={k:os.environ.get(k) for k in base.ENV}
    with TemporaryDirectory() as temp:
        root=Path(temp)
        fixture(root)
        b=RuntimeBackend(root)
        ref,sha=make_ref(root,b)
        check_reject(lambda:r.reference(ref,base.inventory(root)),"wrong Stage 5.3a")
        bad=deepcopy(b.ref_cfg)
        bad["c007"]["image_id"]="unknown"
        check_reject(lambda:r.verify_compiled(bad,"P3",b.ref_cfg,base.inventory(root)),"image/model/CPU")
        matrix=root/"matrix"
        r.run(root,matrix,ref,b,audit,sha)
        assert b.recreates==b.invocations==16 and b.last_case=="P3"
        assert {k:os.environ.get(k) for k in base.ENV}==old
        report=r.analyze(root,matrix,root/"analysis",ref,b,audit,sha)
        assert report["n_runs"]==16 and report["strict_comparability_pass"]
        assert not report["verified_no_loss_all_pairs_all_blocks"]
        assert report["pairs"]["P0_to_P1"]["summaries"]["source_reid"]["reduction_fraction"]["mean"]==.5
        assert report["pairs"]["P1_to_P2"]["summaries"]["resource_fetches"]["reduction_fraction"]["mean"]==.25
        assert report["pairs"]["P2_to_P3"]["blocks"][0]["identities"]["correct_first"]["lost"]==[("c009",2)]
        b.drift=True
        report=r.analyze(root,matrix,root/"drift",ref,b,audit,sha)
        assert not report["strict_comparability_pass"] and not report["gates"]["same_dispatch_schedule"]
        print("[PASS] 16 recreated runs, paired statistics, GT loss retained, schedule drift flagged")
        b.fail_on=17
        check_reject(lambda:r.run(root,root/"failed",ref,b,audit,sha),"synthetic tracking error")
        failed=base.load(root/"failed"/"matrix.json")
        assert not failed["completed"] and failed["failure"]["attempt"]["case"]=="P0"
        assert b.invocations==17 and {k:os.environ.get(k) for k in base.ENV}==old
        print("[PASS] failure recorded, no retry, host environment restored")
    print("All synthetic runtime ablation tests passed.")


if __name__=="__main__":
    main()
