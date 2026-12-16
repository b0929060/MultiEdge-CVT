"""Stage 5.1.4b: real adapter with mock transport, no GPU or Docker."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.predictive_handoff import PredictiveShadow
from src.tracking_integration import TrackingIntegration
from smoke_test_camera_selection import fixture, at
from analyze_predictive_handoff import analyze

class Relay:
    def __init__(self,c): self.c=c; self.calls=[]
    def close(self): pass
    def call(self,path,body=None):
        self.calls.append((path,body))
        if path=='/reset': return {}
        if path=='/identities': return []
        if path=='/handoff/adaptive':
            return dict(decision={'mode':'jpeg'},outcome='accepted',source_reid_calls=0,source_reid_ms=0,
                        transmission={'payload_bytes':1000,'event_id':f'{body["target_camera"]}-{body["event_time"]}'})
        raise AssertionError(path)


def main():
    with tempfile.TemporaryDirectory() as d:
        root=Path(d); m,ctx=fixture(); path=root/'model.json'; path.write_text(json.dumps(m))
        def args(schedule,selection):
            return SimpleNamespace(camera_model=path,camera_context=ctx,camera_selection=selection,handoff_schedule=schedule,
                adaptive_target='both',adaptive_bandwidth_mbps=None,adaptive_ttl=15,adaptive_threshold=.4,reid_interval=10)
        crop=np.zeros((50,60,3),np.uint8)
        for selection in ('broadcast','shadow','active'):
            histories=[]
            for schedule in ('fixed','shadow'):
                out=root/f'{selection}-{schedule}'; x=TrackingIntegration(out,args(schedule,selection),Relay,preflight=lambda _:None)
                for j in range(24):
                    f=1451+j; t=at(f); pos=1400+j*8 if j<13 else 1504+(j-13)*28
                    box=(pos-30,440,pos+30,550)
                    x.observe_source(1,f,box,1920,1080)
                    x.observe_predictive(1,f,t,box,1920,1080,True)
                    if x.due(1,f): x.source(1,f,t,crop)
                x.finish(); x.close()
                histories.append([(p,b.get('target_camera'),b.get('event_time')) for p,b in x.relays['c007'].calls if p=='/handoff/adaptive'])
            assert histories[0]==histories[1]
            report,_=analyze(root/f'{selection}-shadow',root/f'{selection}-fixed')
            assert report['fixed_comparison']['handoff_signature_equal'] and report['evaluated']==24
        print('PASS fixed/shadow identical dispatch and JPEG source bypass in all three camera modes')
        p=PredictiveShadow(args('shadow','broadcast'),('c006','c009'))
        # Approach boundary in supported zone; early recommendation off fixed gate.
        for j in range(8):
            f=1451+j; t=at(f); pos=1450+j*50
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j==0,['c006','c009'])
            if j==0:
                for c in ('c006','c009'): p.feedback(1,f,t,c,{'outcome':'accepted'})
            if r['decision']=='predictive_share': break
        assert r['decision']=='predictive_share' and not r['fixed_due']
        assert p.tracks[1]['virtual']['c009']['outcome']=='unknown_counterfactual'
        print('PASS off-grid early recommendation with unknown virtual delivery')
        p=PredictiveShadow(args('shadow','active'),('c006','c009'))
        for j in range(11):
            f=1451+j; t=at(f); pos=1400+j*8
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j in (0,10),['c009'])
            if j==0: p.feedback(1,f,t,'c009',{'outcome':'accepted'})
        assert r['decision']=='skip_refresh' and r['actual_gate'] and not r['recommended_gate']
        p.feedback(1,f,t,'c009',{'outcome':'accepted'})
        assert p.tracks[1]['virtual']['c009']['accepted_time']==at(1451)
        print('PASS skipped actual ACK cannot refresh counterfactual cache')
        p=PredictiveShadow(args('shadow','broadcast'),('c006','c009'))
        for j in range(11):
            f=1451+j; t=at(f); pos=1400+j*8
            r=p.observe(1,f,t,(pos-30,440,pos+30,550),1920,1080,True,j in (0,10),['c006','c009'])
            if j==0:
                p.feedback(1,f,t,'c006',{'outcome':'deferred'}); p.feedback(1,f,t,'c009',{'outcome':'accepted'})
        assert r['recommended_gate'] and r['decision']=='keep_refresh' and not r['freshness']['c006']['fresh_proxy']
        assert r['freshness']['c009']['fresh_proxy']
        p.feedback(1,f,t,'c006',{'outcome':'unconfirmed'})
        assert p.tracks[1]['actual']['c006']['accepted_time'] is None
        p.expire(t+11); assert not p.tracks
        print('PASS partial acceptance / unsupported target protection / expiration')
        # Missing model: virtual fixed fallback, invalid crop cannot trigger initial sharing.
        a=args('shadow','broadcast'); a.camera_model=root/'missing.json'
        p=PredictiveShadow(a,('c006','c009'))
        f=1451; t=at(f); box=(1400,440,1460,550)
        r=p.observe(2,f,t,box,1920,1080,False,True,['c006','c009'])
        assert r['decision']=='crop_rejected' and not r['recommended_gate']
        f+=1; t=at(f); r=p.observe(2,f,t,box,1920,1080,True,True,['c006','c009'])
        assert r['decision']=='initial_share'
        for j in range(1,11):
            r=p.observe(2,f+j,at(f+j),box,1920,1080,True,j==10,['c006','c009'])
        assert r['decision']=='periodic_fallback' and r['recommended_gate']
        print('PASS invalid crop / incompatible model fallback')
    print('Stage 5.1.4b: all checks passed')
if __name__=='__main__': main()
