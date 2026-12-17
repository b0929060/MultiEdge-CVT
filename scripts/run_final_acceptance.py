"""Stage 5.5a final acceptance: offline regression, idle deployment, observed UI demo.
The observer only issues GET requests. Never starts/stops tracking, sets qdisc,
warms/recreates containers or changes environment. User owns the Dashboard job.
"""
from __future__ import annotations
import argparse,base64,copy,hashlib,json,os,re,subprocess,sys,time
from pathlib import Path
from urllib.request import build_opener,ProxyHandler
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1]
CAMERAS=("c007","c006","c009")
PORTS=dict(zip(CAMERAS,(8007,8006,8009)))
MODEL="S02_train_000_130_official"
FILES=("scripts/run_final_acceptance.py","scripts/smoke_test_final_acceptance.py","docs/final_acceptance.md")
CONSOLIDATION=("scripts/build_final_experiment_report.py","scripts/smoke_test_final_experiment_report.py","docs/final_experiment_consolidation.md")
OLD_FP="0c71a051de6b5f1ce6c65225db81ff7cda2e178fad9d59e3da2c646055f98455"
ENV=dict(MULTIEDGE_OV_PROFILE="t2",MULTIEDGE_RESOURCE_CACHE="1",MULTIEDGE_RPC_KEEPALIVE="0",MULTIEDGE_RPC_DIAGNOSTICS="0")
TESTS=tuple("smoke_test_"+x+".py" for x in (
 "sharing_policy","resource_monitor","reid_workload","adaptive_runtime","adaptive_live","handoff_gt",
 "camera_selection","active_camera_selection","predictive_handoff","predictive_shadow","predictive_active",
 "predictive_cache","source_embedding_reuse","resource_cache","openvino_tuning","rpc_keepalive",
 "target_refresh_shadow","performance_profiling","edge_timing","predictive_performance_integration",
 "dashboard","dashboard_control","camera_selection_dashboard","tracking_preview","live_preview_refinement",
 "integrated_dashboard","repeated_ablation","runtime_ablation","network_ablation","cpu_ablation",
 "final_experiment_report"))
RUN_RE=re.compile(r"\d{8}_\d{6}")
JOB_RE=re.compile(r"\d{8}_\d{6}_[0-9a-f]{8}")
MAX=12*1024*1024
OPENER=build_opener(ProxyHandler({}))

def require(ok,msg):
    if not ok:raise ValueError(msg)
def load(p):return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def write(p,x):
    t=p.with_suffix(".tmp");t.write_text(json.dumps(x,indent=2,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8");t.replace(p)
def git(*args):
    return subprocess.run(["git",*args],cwd=ROOT,check=True,stdout=subprocess.PIPE,text=True,encoding="utf-8").stdout.strip()
def digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda:f.read(4*1024*1024),b""):h.update(b)
    return h.hexdigest()
def source():
    require(git("branch","--show-current")=="integration/predictive-performance","wrong branch")
    require(not git("diff","--name-only") and not git("diff","--name-only","--diff-filter=U"),"unstaged tracked changes/unresolved merge")
    require(set(git("ls-files",*FILES).splitlines())==set(FILES),"stage the three approved Stage 5.5a files")
    require(set(git("diff","--cached","--name-only").splitlines())<=set(FILES),"unrelated staged changes")
    paths=git("ls-files","src","scripts","dashboard","Dockerfile","docker-compose.yml","docker-compose.reid.yml","docker-compose.netem.yml","docker-compose.monitor.yml").splitlines()
    old=hashlib.sha256();now=hashlib.sha256()
    for p in sorted(set(paths)):
        b=p.encode()+b"\0"+bytes.fromhex(digest(ROOT/p));now.update(b)
        if p not in FILES+CONSOLIDATION:old.update(b)
    require(old.hexdigest()==OLD_FP,"core source differs from validated Stage 5.3d; do not silently bypass")
    return dict(head=git("rev-parse","HEAD"),fingerprint=now.hexdigest(),core_fingerprint=old.hexdigest())

def get(base,path,expected=200,raw=False,timeout=20):
    try:
        with OPENER.open(base+path,timeout=timeout) as r:
            data=r.read(MAX+1);status=r.status
    except HTTPError as e:
        with e:data=e.read(MAX+1);status=e.code
    require(status==expected,f"GET {path}: expected {expected}, got {status}")
    require(len(data)<=MAX,"oversized GET response")
    return data if raw else json.loads(data.decode("utf-8"))

def validate_job(st):
    j=st["job"];require(isinstance(j,dict) and JOB_RE.fullmatch(j["id"]),"missing Dashboard job")
    expected=dict(start=145,end=195,offset7=0,interval=10,target="both",benchmark=True,web_preview=True,
                  camera_selection="active",camera_model=MODEL,handoff_schedule="predictive",predictive_policy="v2",configured_bandwidth_mbps=None)
    require(all(j.get(k)==v for k,v in expected.items()),"wrong demo settings: "+str({k:j.get(k) for k,v in expected.items() if j.get(k)!=v}))
    return j["id"]

def validate_preview(obj,job,run=None):
    require(obj["job_id"]==job and obj["enabled"] is True,"preview job mismatch")
    name=obj["run_id"]
    if name is None:
        require(run is None and obj["preview"] is None,"preview lost its run binding")
        return None,{}
    require(RUN_RE.fullmatch(name) and (run is None or name==run),"preview run changed")
    p=obj["preview"]
    if p is None:return name,{}
    require(p["id"]==name,"preview payload refers to wrong run")
    frames={}
    for c,r in p["frames"].items():
        require(c in CAMERAS and r["camera"]==c and type(r["frame_id"]) is int and r["frame_id"]>0,"wrong preview camera/frame")
        require(144.8<=r["video_time"]<=195.1,"preview video time outside demo")
        b=base64.b64decode(r["jpeg_b64"],validate=True)
        require(b.startswith(b"\xff\xd8") and b.endswith(b"\xff\xd9"),"invalid JPEG snapshot")
        frames[c]=dict(frame_id=r["frame_id"],video_time=r["video_time"])
    return name,frames

def validate_deployment_view(d):
    require(d["host_source_reuse"]=="1" and set(d["cameras"])==set(CAMERAS),"Dashboard host reuse or camera list mismatch")
    for c,r in d["cameras"].items():
        require("error" not in r and r["env"]==ENV,f"{c}: deployment env mismatch")
        cfg=r["compiled"];require(cfg and cfg["profile"]=="t2" and cfg["threads"]==2 and cfg["streams"]==1,f"{c}: T2 compiled report mismatch")

def validate_final_projection(detail,summary):
    require(detail["status"]=="complete" and detail["summary"]==summary,"run projection not final or differs from disk")
    v=detail["predictive_view"];p=v["performance"]
    require(v["mode"]=="predictive" and v["policy"]=="predictive-cache-v2" and v["model_compatible"] is True,"wrong dashboard predictive policy")
    require(not v["warnings"],"predictive projection warning: "+str(v["warnings"]))
    require(v["source_reuse_enabled"] is True and v["resource_cache_enabled"] is True,"reuse/cache not enabled")
    require(p["attempts"]==summary["handoff_attempts"] and p["accepted"]==summary["outcome_accepted"] and p["source_reid_calls"]==summary["source_reid_calls"] and p["source_reuse_hits"]==summary["source_embedding_reuse_hits"],"dashboard summary accounting mismatch")

def evidence(results_root):
    from build_final_experiment_report import discover
    s,p=discover(results_root,False)
    require(all(r["matrix_verified"] for r in p),"matrix check incomplete")
    return s,p

def regress(out,results_root):
    require(not out.exists(),"acceptance directory already exists");out.mkdir(parents=True);(out/"regression_logs").mkdir()
    ledger=dict(schema=1,source=source(),regression_pass=False,tests=[],scope="final acceptance; not a benchmark")
    write(out/"acceptance_summary.json",ledger)
    # Do not inherit experimental switches; individual tests set own explicit flags.
    env={k:v for k,v in os.environ.items() if not k.startswith("MULTIEDGE_")}
    env.update(PYTHONIOENCODING="utf-8",PYTHONUNBUFFERED="1")
    for test in TESTS:
        args=[sys.executable,"scripts/"+test]
        if test=="smoke_test_final_experiment_report.py":args+=["--results-root",str(results_root)]
        path=out/"regression_logs"/(test+".log")
        start=time.monotonic()
        try:
            with path.open("wb") as f:r=subprocess.run(args,cwd=ROOT,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=180)
            code=r.returncode
        except subprocess.TimeoutExpired:code=-1
        ledger["tests"].append(dict(test=test,exit_code=code,wall_s=time.monotonic()-start,log=path.relative_to(out).as_posix()))
        write(out/"acceptance_summary.json",ledger)
        print(("[PASS]" if code==0 else "[FAIL]"),test,flush=True)
    require(all(r["exit_code"]==0 for r in ledger["tests"]),"regression failures; inspect logs, do not proceed")
    _,ledger["experiment_provenance"]=evidence(results_root)
    require(source()==ledger["source"],"source changed during regression")
    ledger["regression_pass"]=True;write(out/"acceptance_summary.json",ledger)
    print("[OK] Offline regression:",len(TESTS),"tests")

def prior(out):
    p=load(out/"acceptance_summary.json")
    require(p["regression_pass"] is True and source()==p["source"],"regression not passed or source changed")
    return p

def deployment(base,ref,records):
    import run_integrated_validation as backend
    import run_runtime_ablation as rt
    import run_network_ablation as net
    import run_cpu_ablation as cpu
    status=get(base,"/api/control/status");require(status["state"] in ("idle","exited_ok","stopped","failed"),"Dashboard is busy")
    # Read-only: no warm-up or reset. Require already warm P3 from Stage 5.3d.
    health={c:get("http://127.0.0.1:"+str(PORTS[c]),"/health") for c in CAMERAS}
    require(all(h.get("camera")==c and h.get("status")=="ready" for c,h in health.items()),"health mismatch")
    d=get(base,"/api/deployment");validate_deployment_view(d)
    compiled=backend.snapshots("t2",None);rt.verify_compiled(compiled,"P3",ref,records)
    network=net.network(backend)
    nodes=get(base,"/api/resources")["nodes"]
    require(set(nodes)==set(CAMERAS) and all(v["reachable"] for v in nodes.values()),"dashboard resource node unreachable")
    resources={c:x["snapshot"] for c,x in nodes.items()}
    cpu.verify_resources(resources,1.0)
    for c,v in resources.items():
        r=v["reid"];require(r["model_ready"] is True and r["queue_depth"]==r["active_inference"]==0,f"{c}: model not ready/idle")
        peers=v["peers"];require(set(peers)==set(CAMERAS)-{c} and all(p.get("http_healthy") is True and p.get("stale") is False for p in peers.values()),f"{c}: peer health stale/failed")
    return dict(health=health,dashboard_deployment=d,compiled=compiled,network=network,resources=resources)

def preflight(out,base,results_root):
    import run_repeated_ablation as ab
    import run_runtime_ablation as rt
    p=prior(out);require("preflight" not in p,"preflight already recorded; use fresh acceptance if necessary")
    summaries,prov=evidence(results_root)
    m=load(results_root/prov[-1]["matrix_file"])
    records=ab.inventory(ROOT);fixed=ab.validate_inputs(ROOT,records)
    require(rt.bytes_equal(m["inputs"],records),"demo inputs differ from Stage 5.3d")
    require(len(ab.expected_frame_keys(fixed))==1502 and len(fixed["opportunities"])==21,"unexpected fixed workload")
    d=deployment(base,m["restored_p3"],records)
    for asset in ("/","/app.js","/style.css","/control.js","/preview.js","/camera_selection.js","/predictive.js"):
        require(get(base,asset,raw=True),f"empty asset {asset}")
    models=get(base,"/api/camera-models");require(MODEL in models["models"],"required camera model absent")
    a=next(r["run"] for r in summaries["5.3a"]["runs"] if r["case"]=="A")
    historic=get(base,"/api/run?id="+a)
    require(historic["id"]==a and historic["status"]=="complete" and historic["summary"]["handoff_attempts"]==334 and historic["predictive_view"]["mode"]=="fixed","historical A log unavailable/mismatched")
    require(historic.get("predictive_config") is not None,"historical compiled report missing")
    before=get(base,"/api/live-preview");require(before["state"] not in ("running","stopping"),"preview job busy")
    ids=sorted(r["id"] for r in get(base,"/api/runs")["runs"])
    p["preflight"]=dict(passed=True,base=base,historical_run=a,previous_job_id=before["job_id"],previous_run_ids=ids,inputs=records,deployment=d,matrix_sha256=prov[-1]["matrix_sha256"])
    write(out/"acceptance_summary.json",p);print("[OK] Deployment P3: 3 ready, 6 healthy directed probes, T2, one core/512 MiB, noqueue; historical A readback.")

def audit_demo(run,detail,inputs):
    import run_repeated_ablation as ab
    import run_integrated_validation as backend
    from analyze_predictive_handoff import load as load_log
    from analyze_predictive_active import audit
    from analyze_performance import analyze
    from compare_camera_selection import accounting
    from src.predictive_handoff import CACHE_POLICY,active_policy_hash
    from src.resource_snapshot_cache import summarize_handoffs
    ab.quick_check(ROOT,inputs)
    fixed=ab.validate_inputs(ROOT,inputs)
    rows,start,s=load_log(run);a=audit(rows,start,s);perf=analyze(run);sel=accounting(run)
    m=start["handoff_schedule"];require(m["mode"]=="predictive" and m["policy"]==CACHE_POLICY and m["model_compatible"] is True and m["policy_sha256"]==active_policy_hash(m),"wrong predictive metadata")
    require(start["camera_selection"]["mode"]=="active" and start["camera_selection"]["model_compatible"] is True and m["model_sha256"]==fixed["model_sha256"],"wrong camera selection/model")
    require(start["web_preview"] is True and start["benchmark"] is True and start["bandwidth_mbps"] is None and start["source_reuse_enabled"] is True,"wrong preview benchmark config")
    require(all(s[k]==v for k,v in fixed["parameters"].items() if k!="web_preview"),"demo tracking parameters differ from fixed workload")
    require(s["web_preview"] is True,"preview is not recorded in summary")
    require(backend.frame_keys(run)==ab.expected_frame_keys(fixed) and perf["totals"]["processed_frames"]==1502,"incomplete demo frames")
    c=perf["counts"];cache=summarize_handoffs(rows,expected_enabled=True)
    for k in ("attempts","http_body_bytes","source_reid_calls"):require(c[k]==a["actual_costs"][k]==sel["counts"][k],f"demo {k} mismatch")
    require(c["attempts"]>0 and a["actual_costs"]["accepted"]==c["attempts"] and a["modes"]=={"float32":c["attempts"]},"unexpected transmission mode/outcome in normal P3 demo")
    validate_final_projection(detail,s)
    require(detail["predictive_view"]["performance"]["http_body_bytes"]==c["http_body_bytes"],"dashboard body accounting")
    # Preview is deliberately outside Stage 5.3 timing and GT equivalence scope.
    return dict(run=run.name,frames=1502,handoffs=c["attempts"],accepted=a["actual_costs"]["accepted"],source_reid=c["source_reid_calls"],reuse_hits=s["source_embedding_reuse_hits"],target_reid=c["target_local_reid_calls"],http_body_bytes=c["http_body_bytes"],resource_cache=cache,preview=True,benchmark_comparison=False)

def watch(out,base,results_root,timeout):
    p=prior(out);pre=p.get("preflight") or {};require(pre.get("passed") is True and pre["base"]==base,"preflight missing or wrong port")
    require("demo" not in p,"demo already recorded")
    deadline=time.monotonic()+timeout;job=None;run=None;last={};distinct={c:set() for c in CAMERAS};complete_live=False;history_checked=False
    print("Waiting for NEW Dashboard Active/Predictive v2 preview-enabled job. Start it in browser now.",flush=True)
    while time.monotonic()<deadline:
        st=get(base,"/api/control/status")
        j=st.get("job") or {}
        if not job and j.get("id") and j["id"]!=pre["previous_job_id"]:
            job=validate_job(st);print("Observed new job",job,flush=True)
        if job:
            require(j.get("id")==job,"Dashboard job changed; do not switch jobs mid-test")
            require(st["state"] not in ("failed","stopped","stopping"),"demo failed/stopped: "+str(st.get("output","")[-2000:]))
            pv=get(base,"/api/live-preview");run,frames=validate_preview(pv,job,run)
            if run:require(run not in pre["previous_run_ids"],"demo reused historical run")
            for c,f in frames.items():
                require(c not in last or f["frame_id"]>=last[c]["frame_id"],"preview went backwards")
                last[c]=f;distinct[c].add(f["frame_id"])
            if st["state"]=="running" and pv["state"]=="running":
                complete_live |= set(frames)==set(CAMERAS)
                if run and not history_checked:
                    h=get(base,"/api/run?id="+pre["historical_run"]);q=get(base,"/api/live-preview")
                    require(h["id"]==pre["historical_run"] and q["run_id"]==run and q["job_id"]==job,"history GET changed live binding")
                    history_checked=True;print("Historical API readback kept live job bound",flush=True)
                # Do not inspect deployment during active tracking. Synthetic regression tests the 409 guard.
            if st["state"]=="exited_ok":
                require(st["exit_code"]==0 and run and pv["state"]=="exited_ok" and pv["preview"] and pv["preview"]["complete"] is True,"demo completion/preview mismatch")
                require(complete_live and history_checked and all(len(v)>=2 for v in distinct.values()),"insufficient observed live frames/history evidence; preserve this run")
                detail=get(base,"/api/run?id="+run)
                result=audit_demo(ROOT/"results/adaptive_tracking"/run,detail,pre["inputs"])
                _,prov=evidence(results_root);m=load(results_root/prov[-1]["matrix_file"])
                after=deployment(base,m["restored_p3"],pre["inputs"])
                require(after["compiled"]==pre["deployment"]["compiled"] and source()==p["source"],"deployment or source changed during demo")
                p["demo"]=dict(automated_pass=True,job_id=job,run_id=run,live_all_cameras=True,distinct_frame_counts={c:len(v) for c,v in distinct.items()},history_api_independent=history_checked,final_frames=last,result=result,after_deployment=after,
                    manual_browser_checks="pending user confirmation (not inferred from API)")
                write(out/"acceptance_summary.json",p)
                print("[OK] Live demo API/frames/log accounting and post-demo deployment passed.")
                print("Manual browser checklist still required; no benchmark claims.")
                return
            if frames:print("Live:",run,{c:f["frame_id"] for c,f in frames.items()},flush=True)
        time.sleep(2)
    raise TimeoutError("Observation timeout; no job was stopped. Inspect Dashboard/results before retrying.")

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--phase",choices=("regression","preflight","watch"),required=True)
    a.add_argument("--output",type=Path,required=True)
    a.add_argument("--results-root",type=Path,default=ROOT/"results/performance_profiling")
    a.add_argument("--port",type=int,default=8501)
    a.add_argument("--timeout-s",type=float,default=900)
    opt=a.parse_args();out=opt.output.resolve();root=opt.results_root.resolve();base=f"http://127.0.0.1:{opt.port}"
    try:
        if opt.phase=="regression":regress(out,root)
        elif opt.phase=="preflight":preflight(out,base,root)
        else:watch(out,base,root,opt.timeout_s)
    except BaseException as e:
        if out.is_dir():
            write(out/("failure_"+opt.phase+".json"),dict(phase=opt.phase,type=type(e).__name__,message=str(e)))
        raise

if __name__=="__main__":main()
