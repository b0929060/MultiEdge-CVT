"""V2 cache-aware suppression, real adapter with mock transport."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.predictive_handoff import PredictiveShadow, CACHE_POLICY, SHADOW_POLICY, active_policy_hash
from src.tracking_integration import TrackingIntegration
from smoke_test_camera_selection import fixture, at
from smoke_test_predictive_shadow import Relay
from analyze_predictive_active import audit
from analyze_predictive_handoff import load, analyze


def main():
    with tempfile.TemporaryDirectory() as d:
        root=Path(d); model,ctx=fixture(); path=root/'model.json'; path.write_text(json.dumps(model))
        def args(policy='v2',schedule='predictive',selection='broadcast',ttl=15):
            return SimpleNamespace(camera_model=path,camera_context=ctx,camera_selection=selection,
                handoff_schedule=schedule,predictive_policy=policy,adaptive_target='both',
                adaptive_bandwidth_mbps=None,adaptive_ttl=ttl,adaptive_threshold=.4,reid_interval=10)
        crop=np.zeros((50,60,3),np.uint8); box=(900,440,960,550)
        for selection in ('broadcast','active'):
            reports={}; signatures={}
            for policy,schedule in [('v1','fixed'),('v1','predictive'),('v2','shadow'),('v2','predictive')]:
                name=f'{selection}-{policy}-{schedule}'; out=root/name
                x=TrackingIntegration(out,args(policy,schedule,selection),Relay,preflight=lambda _:None)
                for j in range(41):
                    f=1451+j; t=at(f)
                    x.observe_source(1,f,box,1920,1080)
                    gate=x.observe_predictive(1,f,t,box,1920,1080,True) if x.predictive else x.due(1,f)
                    if gate: x.source(1,f,t,crop)
                x.finish(); x.close(); rows,start,sm=load(out)
                signatures[policy,schedule]=[(r['frame_id'],r['target']) for r in rows if r['kind']=='handoff']
                if schedule!='shadow': reports[policy,schedule]=audit(rows,start,sm)
                else:
                    report,_=analyze(out,root/f'{selection}-v1-fixed')
                    assert report['fixed_comparison']['handoff_signature_equal']
                    assert any(r.get('reason')=='cache_aware_low_risk_freshness' for r in rows)
                if schedule=='predictive':
                    meta=sm['handoff_schedule']; assert meta['policy']==(CACHE_POLICY if policy=='v2' else SHADOW_POLICY)
                    assert meta['policy_sha256']==active_policy_hash(meta)
            assert signatures['v1','fixed']==signatures['v2','shadow']
            assert reports['v1','predictive']['actual_opportunities']==5
            assert reports['v2','predictive']['actual_opportunities']==3
        print('PASS stationary suppression, bounded refresh, shadow invariance, both camera modes, active audit')
        for case in ('deferred','unconfirmed','filtered','expired','edge','missing_model','unstable'):
            a=args(ttl=.5 if case=='expired' else 15)
            if case=='missing_model': a.camera_model=root/'missing.json'
            p=PredictiveShadow(a,('c006','c009'))
            for j in range(11):
                f=1451+j; t=at(f); b=box
                if case=='edge': b=(0,440,40,550)
                if case=='unstable': b=(900+(j%2)*50,440,960+(j%2)*50,550)
                targets=['c009'] if case=='filtered' and j<10 else ['c006','c009']
                r=p.observe(1,f,t,b,1920,1080,True,j in (0,10),targets)
                if j==0:
                    for c in targets: p.feedback(1,f,t,c,{'outcome':case if c=='c006' and case in ('deferred','unconfirmed') else 'accepted'})
            assert r['actual_gate'] and r['reason']!='cache_aware_low_risk_freshness',case
        print('PASS failed or missing ACK, TTL, edge, incompatible model, unstable motion fallback')
        p=PredictiveShadow(args(),('c006','c009'))
        for j in range(11):
            f=1451+j; t=at(f); b=(900+j*5,440,960+j*5,550)
            r=p.observe(1,f,t,b,1920,1080,True,j in (0,10),['c006','c009'])
            if j==0:
                for c in ('c006','c009'): p.feedback(1,f,t,c,{'outcome':'accepted'})
        assert r['motion']['reliable'] and r['motion']['boundary_time_proxy'] is None
        assert r['reason']=='cache_aware_low_risk_freshness' and not r['actual_gate']
        print('PASS reliable non-outward motion suppression')
        for policy in ('v1','v2'):
            p=PredictiveShadow(args(policy),('c006','c009'))
            for j in range(8):
                f=1451+j; t=at(f); pos=1450+j*50
                r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j==0,['c006','c009'])
                if j==0:
                    for c in ('c006','c009'): p.feedback(1,f,t,c,{'outcome':'accepted'})
                if r['decision']=='predictive_share': break
            assert r['decision']=='predictive_share' and r['actual_gate'] and not r['fixed_due']
        print('PASS v1 early sharing preserved')
    print('Stage 5.1.4e: all checks passed')

if __name__=='__main__': main()
