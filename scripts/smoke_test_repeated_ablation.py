"""Dependency-free synthetic tests for Stage 5.3a orchestration, not GPU/Docker."""
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import run_repeated_ablation as r


def check_reject(fn, phrase):
    try:
        fn()
    except (ValueError, RuntimeError) as exc:
        assert phrase in str(exc), str(exc)
    else:
        raise AssertionError("expected rejection: " + phrase)


def fixture(root):
    for path in r.input_paths():
        p = root/path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(path.encode())
    gt = {c:r.hash_file(root/f"{r.GT}/{c}/gt/gt.txt") for c in r.CAMERAS}
    ts = r.hash_file(root/r.TS)
    ctx = dict(scenario="S02",start_s=145,end_s=195,manual_offsets_s={c:0 for c in r.CAMERAS},
               timestamp_sha256=ts,cameras={c:dict(fps=10,frames=2110,width=1920,height=1080,offset=0) for c in r.CAMERAS})
    model = dict(scenario="S02",source="c007",targets=list(r.CAMERAS[1:]),
                 split=dict(train_start_s=0,train_end_exclusive_s=130),cameras=ctx["cameras"],
                 timestamp_sha256=ts,input_sha256=gt)
    (root/r.MODEL).write_text(json.dumps(model))
    fixed = dict(schema_version=1,model_sha256=r.hash_file(root/r.MODEL),gt_sha256=gt,
                 parameters=dict(camera_context=ctx,reid_interval=10,reid_history=5,imgsz=640,conf=.25,
                                 benchmark=True,web_preview=False,adaptive_ttl=15.,adaptive_threshold=.4,
                                 adaptive_bandwidth_mbps=None),
                 opportunities=[dict(camera="c006",gt_id=1),dict(camera="c009",gt_id=2)])
    (root/r.FIXED).write_text(json.dumps(fixed))


class Backend:
    ENV = r.ENV.copy()

    def __init__(self, root):
        self.root = root
        self.invocations = 0
        self.bad_network = False
        self.fail_on = None
        self.invalid_workload = False
        self.lose = True
        self.config = {c:dict(profile="t2",effective=dict(INFERENCE_NUM_THREADS=2,NUM_STREAMS=1),
                              property_errors={},model_sha256=r.hash_file(root/r.REID),container_id=c) for c in r.CAMERAS}

    def fingerprint(self):
        return "synthetic-fingerprint"

    def cmd(self, args, capture=False):
        if args[:2] == ["git", "branch"]:
            return "integration/predictive-performance\n"
        if args[:2] == ["git", "diff"]:
            return ""
        if args[:2] == ["git", "ls-files"]:
            return "\n".join(args[2:])
        if args[:2] == ["git", "rev-parse"]:
            return "synthetic-head"
        if "scripts/network_emulation.py" in args:
            q = "qdisc netem 10: root" if self.bad_network else "qdisc noqueue 0: root refcnt 2"
            return "\n".join(f"=== edge-{c} (eth0 egress) ===\n{q}" for c in r.CAMERAS)
        if "scripts/track_multicam_online.py" in args:
            self.invocations += 1
            if self.invocations == self.fail_on:
                raise RuntimeError("synthetic tracking error")
            assert "--web-preview" not in args and "--adaptive-bandwidth-mbps" not in args
            assert all(os.environ[k] == v for k,v in r.ENV.items())
            name = f"20261217_{self.invocations:06}"
            run = self.root/"results/adaptive_tracking"/name
            run.mkdir(parents=True)
            policy = "synthetic-v2" if "--predictive-policy" in args else None
            (run/"adaptive_summary.json").write_text(json.dumps(dict(handoff_schedule=dict(policy_sha256=policy))))
            return None
        raise AssertionError(args)

    def verify_env(self):
        assert all(os.environ[k] == v for k,v in r.ENV.items())

    def warm(self):
        return None

    def snapshots(self, profile, env):
        assert profile == "t2"
        return self.config

    def examine(self, run, case, camera_mode, schedule, fixed, gt):
        assert (camera_mode,schedule) == r.CASES[case]
        cfg = r.load(run/"integration_config.json")
        assert cfg["label"] == case
        # Intentionally lose one correct identity for D2. A quality loss must
        # survive analysis and must NOT invalidate an otherwise complete matrix.
        first = 1 if self.lose and case == "D2" else 2
        n = {"A":10,"B":9,"C2":8,"D2":6}[case]
        groups = (n+1)//2
        detail = [dict(camera="c006",gt_id=1,correct_first=True,correct_any=True),
                  dict(camera="c009",gt_id=2,correct_first=(first==2),correct_any=True)]
        result = dict(config=cfg,counts=dict(source_groups=groups,attempts=n,source_reid_calls=groups,
                      target_local_reid_calls=2,total_reid_calls=groups+2,match_attempts=2,matched=2,unmatched=0,
                      http_body_bytes=n*100,transmissions=n),
                      actual_costs=dict(source_embedding_reuse_hits=n-groups,accepted=n),
                      fixed_gt=dict(overall=dict(opportunities=2,verified_correct_first=first,
                                    verified_correct_any=2,fixed_first_recovery_lower_bound=first/2,
                                    fixed_any_recovery_lower_bound=1.0),
                                    first_assignment_status=dict(correct=first,wrong=2-first)),
                      resource_cache=dict(total_fetch_calls=2*n-(n-groups),hits=n-groups),
                      schedule=dict(modes={"float32":n},outcomes={"accepted":n},evaluated=10 if schedule=="predictive" else 0,decisions={"skip_refresh":3} if schedule=="predictive" else {}),
                      frames=len(r.expected_frame_keys(fixed)),adapter_wall_s=100+cfg["block"]+cfg["position"],adapter_fps=len(r.expected_frame_keys(fixed))/(100+cfg["block"]+cfg["position"]),
                      tracking_sha256="other" if self.invalid_workload and case=="D2" else "same",
                      frame_keys=r.expected_frame_keys(fixed))
        return result,detail


def main():
    assert all(Counter(block) == Counter(r.CASES.keys()) for block in r.BLOCKS)
    assert all(len({b[i] for b in r.BLOCKS})==4 for i in range(4))
    pairs = [p for block in r.BLOCKS for p in zip(block,block[1:])]
    assert len(pairs) == len(set(pairs)) == 12
    print("[PASS] balanced four-block order and all 12 adjacent case pairs")
    before = {k:os.environ.get(k) for k in r.ENV}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        fixture(root)
        backend = Backend(root)
        records = r.inventory(root)
        assert len(r.validate_inputs(root, records)["opportunities"]) == 2
        backend.bad_network = True
        check_reject(lambda:r.verify_network(backend),"expected noqueue")
        backend.bad_network = False
        matrix = root/"matrix"
        r.run(root,matrix,backend)
        assert backend.invocations == 16
        assert {k:os.environ.get(k) for k in r.ENV} == before
        report = r.analyze(root,matrix,root/"analysis",backend)
        assert report["n_runs"] == 16 and report["strict_comparability_pass"]
        assert not report["verified_no_loss_all_pairs_all_blocks"]
        assert report["aggregate"]["A"]["handoffs"]["n"] == 4
        assert report["pairs"]["A_to_D2"]["summaries"]["handoffs"]["reduction_fraction"]["mean"] == .4
        assert report["pairs"]["A_to_D2"]["blocks"][0]["identities"]["correct_first"]["lost"] == [("c009",2)]
        assert len(list((root/"analysis").glob("*.csv"))) == 4
        print("[PASS] 16-run manifest, env restore, paired summaries, GT loss retained")
        backend.invalid_workload = True
        report = r.analyze(root,matrix,root/"analysis-noncomparable",backend)
        assert not report["strict_comparability_pass"] and not report["gates"]["same_tracking"]
        assert (root/"analysis-noncomparable/repeated_ablation_runs.csv").is_file()
        print("[PASS] noncomparable data kept and flagged, not silently discarded")
        # Bad input hash should never be accepted for re-analysis.
        p = root/r.DETECTOR
        old = p.read_bytes()
        p.write_bytes(b"changed")
        check_reject(lambda:r.analyze(root,matrix,root/"bad",backend),"input bytes differ")
        p.write_bytes(old)
        # Simulated interruption on second attempt: no automatic retry or claimed completion.
        backend.fail_on = 18
        check_reject(lambda:r.run(root,root/"failed",backend),"synthetic tracking error")
        failed = r.load(root/"failed/matrix.json")
        assert failed["completed"] is False and len(failed["runs"]) == 1 and backend.invocations == 18
        assert failed["failure"]["attempt"]["case"] == "B"
        assert {k:os.environ.get(k) for k in r.ENV} == before
        check_reject(lambda:r.analyze(root,root/"failed",root/"bad-failed",backend),"incomplete")
        print("[PASS] input change rejection, failed attempt retained, no retry, incomplete audit refused")
    print("[OK] Stage 5.3a repeated ablation smoke tests passed")


if __name__ == "__main__":
    main()
