"""Stage 5.1.4c: real adapter, mock RPC; no video/GPU/Docker."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.predictive_handoff import PredictiveShadow
from src.tracking_integration import TrackingIntegration
from smoke_test_camera_selection import fixture, at
from smoke_test_predictive_shadow import Relay
from analyze_predictive_handoff import load, key
from analyze_predictive_active import audit, analyze
from smoke_test_active_camera_selection import Relay as GTMockRelay, write_csv, run as run_fixture
from src.fixed_gt_opportunities import build, clock


def main():
    with tempfile.TemporaryDirectory() as d:
        root=Path(d); model,ctx=fixture(); path=root/'model.json'
        path.write_text(json.dumps(model))
        def args(selection='active', schedule='predictive', ttl=15):
            return SimpleNamespace(camera_model=path,camera_context=ctx,camera_selection=selection,
                handoff_schedule=schedule,adaptive_target='both',adaptive_bandwidth_mbps=None,
                adaptive_ttl=ttl,adaptive_threshold=.4,reid_interval=10)
        crop=np.zeros((50,60,3),np.uint8)
        for selection in ('broadcast','shadow','active'):
            x=TrackingIntegration(root/selection,args(selection),Relay,preflight=lambda _:None)
            for j in range(24):
                f=1451+j; t=at(f); pos=1400+j*8 if j<13 else 1504+(j-13)*28
                box=(pos-30,440,pos+30,550)
                x.predictive.expire(t)
                x.observe_source(1,f,box,1920,1080)
                if x.observe_predictive(1,f,t,box,1920,1080,True):
                    x.source(1,f,t,crop)
            x.finish(); x.close()
            rows,start,sm=load(root/selection)
            report=audit(rows,start,sm)
            assert report['actual_costs']['attempts']==sm['handoff_attempts']
            assert report['actual_costs']['source_reid_calls']==0
            # The auditor must reject an invented ACK in the schedule log.
            import copy
            corrupt=copy.deepcopy(rows)
            first=next(r for r in corrupt if r['kind']=='predictive_handoff')
            first['freshness']['c006']['actual']={'attempt_time':at(1451),'accepted_time':at(1451),'outcome':'accepted','event_id':'invented'}
            try: audit(corrupt,start,sm)
            except ValueError as exc: assert 'ACK provenance' in str(exc)
            else: raise AssertionError('invented ACK was accepted')
            decisions=[r for r in rows if r['kind']=='predictive_handoff']
            sent=[r for r in rows if r['kind']=='handoff']
            assert {key(r) for r in sent}=={key(r) for r in decisions if r['actual_gate']}
            assert all(r['actual_gate']==r['recommended_gate'] for r in decisions)
            assert all(sorted(r['target'] for r in sent if key(r)==key(q))==sorted(q['candidate_targets'])
                       for q in decisions if q['actual_gate'])
            assert sm['handoff_schedule']['mode']=='predictive' and sm['source_reid_calls']==0
            assert not any(r['freshness'][c]['virtual'] for r in decisions for c in ('c006','c009'))
            assert any(r['decision']=='predictive_share' and r['actual_gate'] for r in decisions)
            if selection!='active':
                assert any(r['decision']=='predictive_share' and not r['fixed_due'] and r['actual_gate'] for r in decisions)
            if selection=='active':
                assert any(r['decision']=='skip_refresh' and r['fixed_due'] and not r['actual_gate'] for r in decisions)
                assert len(sent)<6
        # Fast approach also gives an actual off-grid dispatch with Active selection.
        x=TrackingIntegration(root/'active-early',args(),Relay,preflight=lambda _:None)
        for j in range(8):
            f=1451+j; t=at(f); pos=1450+j*50; box=(pos-30,440,pos+30,550)
            x.observe_source(1,f,box,1920,1080)
            if x.observe_predictive(1,f,t,box,1920,1080,True): x.source(1,f,t,crop)
        x.finish(); x.close()
        rows,_,_=load(root/'active-early')
        assert any(r['kind']=='predictive_handoff' and r['decision']=='predictive_share' and not r['fixed_due'] and r['actual_gate'] for r in rows)
        print('PASS actual early dispatch / skip / candidate accounting / JPEG bypass in three camera modes')
        # Test each target independently. A failed latest attempt cannot refresh
        # its timestamp or enable skipping, even if the other target accepts.
        p=PredictiveShadow(args('broadcast'),('c006','c009'))
        for j in range(11):
            f=1451+j; t=at(f); pos=1400+j*8
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j in (0,10),['c006','c009'])
            if j==0:
                assert r['actual_gate'] and r['decision']=='initial_share'
                p.feedback(1,f,t,'c006',{'outcome':'deferred'})
                p.feedback(1,f,t,'c009',{'outcome':'accepted'})
        assert r['actual_gate'] and r['decision']=='keep_refresh'
        assert not r['freshness']['c006']['fresh_proxy'] and r['freshness']['c009']['fresh_proxy']
        p.feedback(1,f,t,'c009',{'outcome':'unconfirmed'})
        assert p.tracks[1]['actual']['c009']['accepted_time']==at(1451)
        assert p.tracks[1]['actual']['c009']['outcome']=='unconfirmed'
        assert p.tracks[1]['actual']['c006']['accepted_time'] is None
        p.expire(t+11); assert not p.tracks
        # Filtered target cannot acquire a synthetic ACK, or accept feedback from
        # an unscheduled target. A subsequent newly eligible target stays stale.
        p=PredictiveShadow(args(),('c006','c009'))
        for j in range(11):
            f=1451+j; t=at(f); pos=1400+j*8
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j in (0,10),['c009'] if j<10 else ['c006','c009'])
            if j==0:
                p.feedback(1,f,t,'c009',{'outcome':'accepted'})
                try: p.feedback(1,f,t,'c006',{'outcome':'accepted'})
                except RuntimeError: pass
                else: raise AssertionError('unscheduled feedback accepted')
        assert r['decision']=='keep_refresh' and r['actual_gate'] and r['freshness']['c006']['actual'] is None
        print('PASS per-target partial acceptance / defer / unconfirmed / filtered target / expiration')
        # Supported nonurgent motion: max interval protects against indefinite skip.
        p=PredictiveShadow(args(),('c006','c009'))
        for j in range(21):
            f=1451+j; t=at(f); pos=1350+j*4
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j>=10,['c009'])
            if j==0: p.feedback(1,f,t,'c009',{'outcome':'accepted'})
            if 10<=j<20: assert r['decision']=='skip_refresh' and not r['actual_gate']
        assert r['actual_gate'] and r['reason']=='max_refresh'
        # Missing model falls back to fixed schedule measured from its own attempt.
        a=args(); a.camera_model=root/'missing.json'; p=PredictiveShadow(a,('c006','c009'))
        for j in range(12):
            f=1451+j; t=at(f)
            r=p.observe(1,f,t,(1400,440,1460,550),1920,1080,j!=0,j in (0,1,11),['c009'])
            assert r['actual_gate']==(j in (1,11))
        assert r['reason']=='model_or_clock_incompatible'
        print('PASS initial valid crop / maximum refresh / incompatible model fixed fallback')
        # TTL is in video time; an ACK is not a direct cache query.
        p=PredictiveShadow(args(ttl=.5),('c006','c009'))
        for j in range(11):
            f=1451+j; t=at(f); pos=1400+j*8
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j in (0,10),['c009'])
            if j==0: p.feedback(1,f,t,'c009',{'outcome':'accepted'})
        assert r['actual_gate'] and r['decision']=='keep_refresh' and not r['freshness']['c009']['fresh_proxy']
        print('PASS TTL freshness protection')
        # Run a paired end-to-end fixed-denominator evaluation on synthetic GT.
        gt=root/'gt'
        for c,items in {'c007':[(1455,1),(1455,2)],'c006':[(1457,1),(1458,2)],'c009':[(1457,1)]}.items():
            write_csv(gt/c/'gt'/'gt.txt',[[f,g,0,0,10,10,1] for f,g in items])
        base,_=run_fixture(root,'active',path,ctx,name='gt-fixed')
        reference,_=run_fixture(root,'shadow',path,ctx,name='gt-reference')
        fset=build(reference,gt)
        a=args(); a.start=145.; a.end=195.; a.benchmark=True; a.web_preview=False
        a.reid_history=5; a.imgsz=640; a.conf=.25
        peers={}
        def factory(c):
            r=GTMockRelay(c); r.peers=peers; peers[c]=r; return r
        out=root/'gt-predictive'; x=TrackingIntegration(out,a,factory,preflight=lambda _:None)
        for j in range(5):
            f=1451+j; t=at(f); box=(1370+j*20,440,1430+j*20,550)
            x.observe_source(1,f,box,1920,1080)
            if x.observe_predictive(1,f,t,box,1920,1080,j==4): x.source(1,f,t,crop)
        track=[['camera','frame_id','global_time','local_id','x1','y1','x2','y2'],['c007',1455,round(at(1455),3),1,0,0,10,10]]
        for c in ('c006','c009'):
            f=1457; t=clock(ctx,c,f); x.match(c,20,f,t,np.ones(512,np.float32))
            track.append([c,f,round(t,3),20,0,0,10,10])
        x.finish(); x.close(); write_csv(out/'tracking_results.csv',track)
        report=analyze(out,base,fset,gt)
        assert report['fixed_gt_predictive']['overall']['opportunities']==3
        assert report['fixed_gt_predictive']['overall']['verified_correct_any']==1
        assert report['identity_changes']['correct_any']['lost']==[]
        assert report['actual_cost_comparison']['attempts']['change']==0
        print('PASS paired actual-cost audit and fixed GT evaluator on synthetic data')
    print('Stage 5.1.4c: all checks passed')

if __name__=='__main__': main()
