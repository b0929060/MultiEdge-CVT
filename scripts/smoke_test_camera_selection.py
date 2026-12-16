"""Synthetic selector/accounting tests; optional installed adapter mock integration."""
import argparse
import copy
import csv
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.camera_selection import ShadowSelector,CLOCK,GRID,CAMERAS
from analyze_camera_selection import analyze


def stats(n,a,p=0,over=0):
    return dict(eligible_source_ids=n,observed_arrivals=a,prior_only=p,not_observed=n-a-p,
                ambiguous_target=0,overlap_arrivals=over,nonnegative_arrivals=a-over,
                observed_arrival_fraction=a/n if n else None,timing_support_ok=a>=5,
                exit_to_entry_s={k:(-.5 if over else 1.) if a else None for k in ('min','p10','median','p90','max')})


def fixture():
    offs=dict(c007=.061,c006=0.,c009=.66)
    ctx=dict(scenario='S02',start_s=145.,end_s=195.,official_offsets_s=offs,manual_offsets_s={c:0. for c in CAMERAS},timestamp_sha256='fixture',cameras={c:dict(fps=10.,offset=offs[c],frames=3000,width=1920,height=1080) for c in CAMERAS})
    m=dict(schema_version=1,scenario='S02',source='c007',targets=['c006','c009'],clock=CLOCK,
           settings=dict(grid=GRID,direction_min_motion=.015,min_arrival_support=5),
           split=dict(train_start_s=0.,train_end_exclusive_s=130.),
           routes=dict(c006=stats(37,2,32),c009=stats(48,40,1,9)),
           by_exit_zone={'r1c2':dict(c006=stats(10,0,8),c009=stats(10,8,0,2))},
           by_exit_zone_direction={'r1c2/right':dict(c006=stats(8,0,6),c009=stats(8,7,0,2))})
    m.update({k:copy.deepcopy(ctx[k]) for k in ('official_offsets_s','manual_offsets_s','timestamp_sha256','cameras')})
    return m,ctx


def observe(sel,lid=1,begin=1451,stationary=False):
    for j in range(5):
        x=1400+(0 if stationary else j*20)
        sel.observe(lid,begin+j,(x-30,440,x+30,550),1920,1080)
    return begin+4


def at(frame): return .061+(frame-1)/10


def selector_tests(root):
    m,ctx=fixture();path=root/'camera_model.json'
    def make(model=m,context=ctx):
        path.write_text(json.dumps(model));return ShadowSelector(path,context)
    s=make();assert s.model is not None,s.error
    assert s.decide(1,1451,at(1451),['c006','c009'])['fallback_reason']=='insufficient_recent_history'
    f=observe(s); d=s.decide(1,f,at(f),['c006','c009'])
    assert d['recommended_targets']==['c009'] and d['actual_targets']==['c006','c009'] and d['evidence']['zone']['c006']['prior_only']==8
    assert s.decide(1,f,at(f)+8,['c006','c009'])['fallback_reason']=='event_clock_mismatch'
    assert s.decide(1,f,at(f),['c006'])['fallback_reason']=='fixed_target_configuration'
    f=observe(s,2,stationary=True);assert s.decide(2,f,at(f),['c006','c009'])['fallback_reason']=='unknown_direction'
    s.observe(1,1500,(1400,440,1460,550),1920,1080);assert s.decide(1,1500,at(1500),['c006','c009'])['fallback_reason']=='insufficient_recent_history'
    s=make();f=observe(s);s.observe(1,f+1,(1,2,3,4),640,480);assert s.decide(1,f+1,at(f+1),['c006','c009'])['fallback_reason']=='insufficient_recent_history'
    m2=copy.deepcopy(m);m2['by_exit_zone_direction']['r1c2/right']['c006']=stats(8,1,6,1)
    s=make(m2);f=observe(s);assert s.decide(1,f,at(f),['c006','c009'])['fallback_reason']=='alternative_observed_arrival'
    m2=copy.deepcopy(m);m2['by_exit_zone_direction']={};s=make(m2);f=observe(s);assert s.decide(1,f,at(f),['c006','c009'])['fallback_reason']=='missing_conditional_evidence'
    m2=copy.deepcopy(m);m2['by_exit_zone_direction']['r1c2/right']['c006']=stats(3,0);s=make(m2);f=observe(s);assert s.decide(1,f,at(f),['c006','c009'])['fallback_reason']=='insufficient_zone_direction_denominator'
    m2=copy.deepcopy(m);m2['manual_offsets_s']['c007']=-8;s=make(m2);assert not s.model and 'manual_offsets' in s.error
    m2=copy.deepcopy(m);m2['routes']['c006']['observed_arrival_fraction']=.9;s=make(m2);assert not s.model
    bad=copy.deepcopy(ctx);bad['start_s']=140;s=make(context=bad);assert not s.model
    s=ShadowSelector(root/'missing.json',ctx);assert not s.model and s.decide(1,1451,at(1451),['c006','c009'])['recommended_targets']==['c006','c009']
    print('[PASS] model schema/clock/guard, causal history, conditional evidence, overlap protection and fallback')
    s=make();f=observe(s);return s,f,path,ctx


def accounting_tests(root,s,f):
    run=root/'run';run.mkdir();ev=run/'handoff_evaluation';ev.mkdir()
    meta=s.metadata();start=dict(kind='run_start',camera_selection=meta,targets=['c006','c009'])
    d=s.decide(1,f,at(f),start['targets']);d.update(kind='camera_selection',camera='c007',frame_id=f,local_id=1,global_time=at(f),attempted_targets=start['targets'],transmitted_targets=start['targets'],accepted_targets=start['targets'])
    rows=[start]
    for c,size in [('c006',3000),('c009',1000)]:
        rows.append(dict(kind='handoff',target=c,frame_id=f,local_id=1,global_time=at(f),result=dict(outcome='accepted',source_reid_calls=1,transmission=dict(event_id=c,payload_bytes=size))))
    rows.append(d)
    pairs=[]
    for c,lid,status in [('c006',4,'correct'),('c006',4,'correct'),('c009',5,'unknown')]:
        r=dict(kind='match',camera=c,local_id=lid,frame_id=f+len(rows),result=dict(matched=True,event_id=c));rows.append(r)
        pairs.append(dict(log_line=len(rows),camera=c,local_id=lid,frame_id=r['frame_id'],event_id=c,status=status,source_frame=f,source_local_id=1))
    (run/'adaptive_tracking.jsonl').write_text('\n'.join(map(json.dumps,rows))+'\n');(run/'adaptive_summary.json').write_text(json.dumps(dict(camera_selection=meta,handoff_attempts=2,outcome_accepted=2,source_reid_calls=2)))
    report=dict(run=run.name,run_parameters=start,iou_threshold=.5,all_match_requests=dict(correct=2,wrong=0,unknown=1),first_assignment_per_target_local_id=dict(correct=1,wrong=0,unknown=1));(ev/'evaluation_summary.json').write_text(json.dumps(report))
    for name,items in [('match_evaluation.csv',pairs),('assignment_evaluation.csv',[pairs[0],pairs[2]])]:
        with (ev/name).open('w',newline='') as file:
            w=csv.DictWriter(file,fieldnames=list(pairs[0]));w.writeheader();w.writerows(items)
    r,details=analyze(run,ev);assert r['potential_attempt_reduction']==.5 and r['potential_http_body_reduction']==.75
    assert r['gt_risk']['all_match_requests']['counts']['excluded_correct']==2 and r['gt_risk']['first_assignment_per_target_local_id']['counts']['excluded_correct']==1
    assert r['gt_risk']['all_match_requests']['counts']['unknown']==1 and len(details)==3
    d['attempted_targets']=['c009'];(run/'adaptive_tracking.jsonl').write_text('\n'.join(map(json.dumps,rows))+'\n')
    try: analyze(run,ev)
    except ValueError as exc: assert 'shadow changed' in str(exc)
    else: raise AssertionError('changed dispatch not caught')
    print('[PASS] counterfactual HTTP bytes, repeated/first GT exposure, unknown handling, dispatch invariant')


def adapter_test(root,path,ctx):
    import numpy as np
    from src.tracking_integration import TrackingIntegration
    class Relay:
        def __init__(self,c): self.calls=[];self.c=c
        def call(self,p,b=None):
            self.calls.append((p,b))
            if p=='/reset': return {}
            if p=='/identities': return []
            if p=='/handoff/adaptive':
                return dict(decision=dict(mode='jpeg'),outcome='accepted',source_reid_calls=0,source_reid_ms=0,transmission=dict(event_id=b['target_camera'],payload_bytes=1234))
            raise AssertionError(p)
        def close(self): pass
    for mode in ('broadcast','shadow'):
        a=SimpleNamespace(adaptive_target='both',adaptive_bandwidth_mbps=None,adaptive_ttl=15.,adaptive_threshold=.4,reid_interval=10,camera_selection=mode,camera_model=path,camera_context=ctx)
        out=root/mode;x=TrackingIntegration(out,a,Relay,preflight=lambda _:None)
        try:
            for j in range(5): x.observe_source(1,1451+j,(1370+j*20,440,1430+j*20,550),1920,1080)
            assert x.source(1,1455,at(1455),np.zeros((40,50,3),np.uint8))==[]
            assert [b['target_camera'] for p,b in x.relays['c007'].calls if p=='/handoff/adaptive']==['c006','c009']
            assert not any(p=='/reid/local' for p,b in x.relays['c007'].calls)
            x.finish()
        finally: x.close()
        rows=[json.loads(line) for line in (out/'adaptive_tracking.jsonl').read_text().splitlines()];ds=[r for r in rows if r['kind']=='camera_selection']
        assert len(ds)==(mode=='shadow')
        if ds: assert ds[0]['recommended_targets']==['c009'] and ds[0]['accepted_targets']==['c006','c009']
    print('[PASS] installed adapter: broadcast and shadow dispatch parity, JPEG no source extraction')


def main():
    p=argparse.ArgumentParser();p.add_argument('--core-only',action='store_true');a=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);s,f,path,ctx=selector_tests(root);accounting_tests(root,s,f)
        if not a.core_only: adapter_test(root,path,ctx)
    print('[OK] Core synthetic tests passed' if a.core_only else '[OK] Camera selection smoke tests passed')
if __name__=='__main__':main()
