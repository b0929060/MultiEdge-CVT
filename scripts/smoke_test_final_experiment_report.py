"""Audit the real pinned summary dataset and negative controls without Docker."""
from copy import deepcopy
from pathlib import Path
import argparse
import build_final_experiment_report as b

def rejects(fn,message):
    try:fn()
    except ValueError as e:
        if message not in str(e):raise
        return
    raise AssertionError("Expected rejection: "+message)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results-root",type=Path,required=True)
    p.add_argument("--allow-missing-manifests",action="store_true")
    a=p.parse_args()
    s,prov=b.discover(a.results_root.resolve(),a.allow_missing_manifests)
    assert sum(v["n_runs"] for v in s.values())==56
    for k,v in s.items():assert b.audit(k,v)
    print("[PASS] pinned summaries, workload, aggregates, per-block comparisons")
    broken=deepcopy(s["5.3a"]);broken["runs"][0]["source_reid"]+=1
    rejects(lambda:b.audit("5.3a",broken),": Re-ID")
    broken=deepcopy(s["5.3a"]);broken["aggregate"]["A"]["handoffs"]["mean"]+=1
    rejects(lambda:b.audit("5.3a",broken),": aggregate")
    broken=deepcopy(s["5.3b"]);broken["pairs"]["P0_to_P3"]["blocks"][0]["metrics"]["adapter_wall_s"]["delta"]+=1
    rejects(lambda:b.audit("5.3b",broken),": pair arithmetic")
    broken=deepcopy(s["5.3c"]);broken["pairs"]["L_U_to_L_A"]["blocks"][0]["identities"]["correct_any"]["lost"]=[["c007",999]]
    rejects(lambda:b.audit("5.3c",broken),": observed GT loss")
    broken=deepcopy(s["5.3d"]);next(o for o in broken["observed_per_run"] if o["case"]=="C025_A")["reasons"]["source_overloaded_offload"]=0
    rejects(lambda:b.audit("5.3d",broken),": JPEG evidence")
    if not all(r["matrix_verified"] for r in prov):
        rejects(lambda:b.discover(a.results_root.resolve(),False),"pinned matrix missing")
    print("[PASS] corrupted totals, aggregates, pair differences, GT loss and JPEG evidence rejected")
    print("All final experiment consolidation smoke tests passed.")
if __name__=="__main__":main()
