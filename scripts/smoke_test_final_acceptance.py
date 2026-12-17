"""No Docker, GUI or models: synthetic acceptance validator and watcher tests."""
import base64,copy,tempfile
from pathlib import Path
from unittest.mock import patch
import run_final_acceptance as f

JOB="20261217_180001_ab123456"
RUN="20261217_180002"
OLD="20261217_131303"
PARAMS=dict(id=JOB,start=145,end=195,offset7=0,interval=10,target="both",benchmark=True,web_preview=True,
            camera_selection="active",camera_model=f.MODEL,handoff_schedule="predictive",predictive_policy="v2",configured_bandwidth_mbps=None)
def reject(fn,needle):
    try:fn()
    except ValueError as e:
        assert needle in str(e),str(e)
    else:raise AssertionError("accepted invalid "+needle)
def snapshot(frame,done=False):
    # marker-only byte fixture; production validation checks JPEG markers, not decoded image content.
    jpeg=base64.b64encode(b"\xff\xd8synthetic\xff\xd9").decode()
    return dict(job_id=JOB,run_id=RUN,enabled=True,state="exited_ok" if done else "running",
      preview=dict(id=RUN,complete=done,frames={c:dict(camera=c,frame_id=frame,video_time=145+frame/1000,jpeg_b64=jpeg) for c in f.CAMERAS}))
def main():
    assert f.validate_job(dict(job=PARAMS))==JOB
    reject(lambda:f.validate_job(dict(job=dict(PARAMS,web_preview=False))),"demo settings")
    name,frames=f.validate_preview(snapshot(1451),JOB);assert name==RUN and set(frames)==set(f.CAMERAS)
    reject(lambda:f.validate_preview(snapshot(1451),JOB,OLD),"run changed")
    bad=snapshot(1451);bad["preview"]["frames"]["c006"]["jpeg_b64"]="YmFk"
    reject(lambda:f.validate_preview(bad,JOB),"invalid JPEG")
    compiled=dict(profile="t2",threads=2,streams=1)
    d=dict(host_source_reuse="1",cameras={c:dict(env=f.ENV.copy(),compiled=compiled.copy()) for c in f.CAMERAS})
    f.validate_deployment_view(d);bad=copy.deepcopy(d);bad["cameras"]["c007"]["compiled"]["threads"]=4
    reject(lambda:f.validate_deployment_view(bad),"T2 compiled")
    summary=dict(handoff_attempts=250,outcome_accepted=250,source_reid_calls=130,source_embedding_reuse_hits=120)
    detail=dict(status="complete",summary=summary,predictive_view=dict(mode="predictive",policy="predictive-cache-v2",model_compatible=True,
          warnings=[],source_reuse_enabled=True,resource_cache_enabled=True,performance=dict(attempts=250,accepted=250,source_reid_calls=130,source_reuse_hits=120)))
    f.validate_final_projection(detail,summary);bad=copy.deepcopy(detail);bad["predictive_view"]["performance"]["accepted"]=249
    reject(lambda:f.validate_final_projection(bad,summary),"accounting mismatch")
    print("[PASS] job configuration, job binding, JPEG markers, deployment and final projection")
    with tempfile.TemporaryDirectory() as tmp:
        out=Path(tmp);base="http://127.0.0.1:8501";state=dict(head="test")
        ledger=dict(regression_pass=True,source=state,preflight=dict(passed=True,base=base,historical_run=OLD,previous_job_id=None,previous_run_ids=[OLD],inputs={},deployment=dict(compiled={})))
        f.write(out/"acceptance_summary.json",ledger)
        n=0
        def fake_get(base,path):
            nonlocal n
            if path=="/api/control/status":
                n+=1;return dict(state="exited_ok" if n>=3 else "running",job=PARAMS,exit_code=0 if n>=3 else None)
            if path=="/api/live-preview":return snapshot(1450+n,n>=3)
            if path=="/api/run?id="+OLD:return dict(id=OLD)
            if path=="/api/run?id="+RUN:return detail
            raise AssertionError(path)
        with patch.object(f,"source",return_value=state),patch.object(f,"get",side_effect=fake_get),patch.object(f,"audit_demo",return_value=dict(run=RUN)),patch.object(f,"deployment",return_value=dict(compiled={})),patch.object(f,"evidence",return_value=({},[dict(matrix_file="matrix.json")])),patch.object(f.time,"sleep"):
            f.write(out/"matrix.json",dict(restored_p3={}))
            f.watch(out,base,out,30)
        r=f.load(out/"acceptance_summary.json")["demo"]
        assert r["automated_pass"] and r["history_api_independent"] and r["manual_browser_checks"].startswith("pending")
    print("[PASS] full mock observer lifecycle and manual UI remains unverified")
    print("All final acceptance smoke tests passed.")
if __name__=="__main__":main()
