"""Mock RPC integration, actual dispatch accounting and fixed GT denominator."""
import copy
import csv
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.tracking_integration import TrackingIntegration
from src.active_camera_selection import active_dispatch
from src.fixed_gt_opportunities import build,clock,PARAMS
from compare_camera_selection import compare,accounting
from smoke_test_camera_selection import fixture,at

class Relay:
    def __init__(self,c): self.c=c; self.calls=[]; self.events={}; self.ids={}
    def call(self,p,b=None):
        self.calls.append((p,b))
        if p=='/reset': self.events.clear();self.ids.clear();return {}
        if p=='/identities': return list(self.ids.values())
        if p=='/handoff/adaptive':
            t=b['target_camera'];eid=f'{t}-{len(self.calls)}';gid=b['global_id']; self.peers[t].events[eid]=gid
            return dict(decision=dict(mode='jpeg'),outcome='accepted',source_camera='c007',target_camera=t,global_id=gid,source_reid_calls=0,source_reid_ms=0,transmission=dict(event_id=eid,payload_bytes=100,response=dict(event_id=eid,accepted=True,camera=t)))
        if p=='/match':
            lid=b['local_id']; row=dict(camera=self.c,local_id=lid,matched=bool(self.events))
            if self.events:
                eid,gid=next(iter(self.events.items()));row.update(event_id=eid,global_id=gid,source_camera='c007',similarity=.8); self.ids[lid]=dict(row,assigned_time=b['event_time'])
            return row
        raise AssertionError(p)
    def close(self): pass

def write_csv(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',newline='',encoding='utf-8') as f: csv.writer(f).writerows(rows)

def run(root,mode,model,ctx,*,stationary=False,target='both',name=None):
    a=SimpleNamespace(adaptive_target=target,adaptive_bandwidth_mbps=None,adaptive_ttl=15.,adaptive_threshold=.4,reid_interval=10,reid_history=5,camera_selection=mode,camera_model=model,camera_context=ctx,start=145.,end=195.,benchmark=True,web_preview=False,imgsz=640,conf=.25)
    out=root/(name or mode); peers={}
    def factory(c): r=Relay(c); r.peers=peers; peers[c]=r;return r
    x=TrackingIntegration(out,a,factory,preflight=lambda _:None)
    try:
        for j in range(5):
            delta=0 if stationary else j*20;x.observe_source(1,1451+j,(1370+delta,440,1430+delta,550),1920,1080)
        x.source(1,1455,at(1455),np.zeros((40,50,3),np.uint8))
        sent=[b['target_camera'] for p,b in peers['c007'].calls if p=='/handoff/adaptive'];assert not any(p=='/reid/local' for p,b in peers['c007'].calls)
        track=[['camera','frame_id','global_time','local_id','x1','y1','x2','y2'],['c007',1455,round(at(1455),3),1,0,0,10,10]]
        for c in ('c006','c009'):
            lid=20 if mode=='active' else 10; f=1457; t=clock(ctx,c,f)
            x.match(c,lid,f,t,np.ones(512,np.float32));track.append([c,f,round(t,3),lid,0,0,10,10])
        x.finish();write_csv(out/'tracking_results.csv',track)
    finally: x.close()
    return out,sent

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);m,ctx=fixture();model=root/'model.json';model.write_text(json.dumps(m));gt=root/'gt'
        # GT identity 2 is not detected, but must stay in the denominator. ID 3 is target prior-only.
        for c,rows in {'c007':[[1455,1],[1455,2],[1460,3]],'c006':[[1457,1],[1458,2],[1451,3]],'c009':[[1457,1]]}.items():
            write_csv(gt/c/'gt'/'gt.txt',[[f,g,0,0,10,10,1] for f,g in rows])
        b,bs=run(root,'broadcast',model,ctx);s,ss=run(root,'shadow',model,ctx);a,ac=run(root,'active',model,ctx)
        assert bs==ss==['c006','c009'] and ac==['c009']
        assert run(root,'active',model,ctx,stationary=True,name='fallback')[1]==bs
        assert run(root,'active',root/'missing.json',ctx,name='missing')[1]==bs
        assert run(root,'active',model,ctx,target='c006',name='fixed')[1]==['c006']
        bad={'candidate_targets':bs,'recommended_targets':[],'excluded_targets':bs};assert active_dispatch(bad,bs)==bs and bad['fallback_reason']=='invalid_active_recommendation'
        print('[PASS] Broadcast/Shadow parity, Active filters only recommended targets, fallback, fixed target, JPEG source bypass')
        f=build(s,gt);assert len(f['opportunities'])==3
        r,bd,ad=compare(b,a,gt,f);assert r['actual_reduction_fraction']['attempts']==.5 and r['actual_reduction_fraction']['http_body_bytes']==.5
        assert r['broadcast']['fixed_gt']['overall']['verified_correct_first']==2 and r['active']['fixed_gt']['overall']['verified_correct_first']==1
        assert r['first_recovery_changes']['lost']==[dict(camera='c006',gt_id=1)]
        assert r['active']['fixed_gt']['overall']['opportunities']==r['broadcast']['fixed_gt']['overall']['opportunities']==3
        print('[PASS] fixed denominator includes undetected GT, excludes prior-only, deduplicates across changed local IDs; real filtered counts and lost GT identity')
        p=a/'adaptive_summary.json';old=p.read_text(); v=json.loads(old);v['adaptive_threshold']=.9;p.write_text(json.dumps(v))
        try: compare(b,a,gt,f)
        except ValueError as e: assert 'parameters differ' in str(e)
        else: raise AssertionError('parameter mismatch accepted')
        p.write_text(old);p=a/'adaptive_tracking.jsonl';old=p.read_text();rows=[json.loads(line) for line in old.splitlines()];next(r for r in rows if r['kind']=='camera_selection')['actual_targets']=bs;p.write_text('\n'.join(map(json.dumps,rows)))
        try: accounting(a)
        except ValueError as e: assert 'dispatch mismatch' in str(e)
        else: raise AssertionError('invalid dispatch accepted')
        p.write_text(old)
        path=gt/'c006/gt/gt.txt';path.write_text(path.read_text()+'\n')
        try: compare(b,a,gt,f)
        except ValueError as e: assert 'GT hashes differ' in str(e)
        else: raise AssertionError('changed GT accepted')
        print('[PASS] rejects changed parameters, dispatch mismatch and changed GT')
    print('[OK] Active camera selection smoke tests passed')
if __name__=='__main__':main()
