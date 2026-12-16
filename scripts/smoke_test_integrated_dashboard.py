"""Dashboard control, log projection and readback smoke tests using real integrated synthetic runtime."""
import json,os,sys,tempfile,subprocess,threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import urlopen,Request
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from dashboard_predictive import options,PredictiveView,historical_config,deployment
from dashboard_control import Controller
import run_dashboard as d
from src.tracking_integration import TrackingIntegration
from src.source_embedding_reuse import PROTOCOL
from smoke_test_source_embedding_reuse import Worker,fixture_runtime
from smoke_test_camera_selection import fixture,at
import numpy as np

def main():
    with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'MULTIEDGE_SOURCE_REUSE':'1','MULTIEDGE_RESOURCE_CACHE':'1'}):
        root=Path(tmp);model,ctx=fixture();folder=root/'results/spatiotemporal/example';folder.mkdir(parents=True);p=folder/'camera_model.json';p.write_text(json.dumps(model));runs=root/'results/adaptive_tracking';runs.mkdir(parents=True)
        for cam in ('broadcast','shadow','active'):
            for sch in ('fixed','shadow','predictive'):
                pol='v1' if sch=='fixed' else 'v2';_,_,_,_,argv=options(root,dict(camera_selection=cam,camera_model='example',handoff_schedule=sch,predictive_policy=pol))
                assert ('--camera-model' in argv)==(cam!='broadcast' or sch!='fixed')
                assert ('--predictive-policy' in argv)==(sch!='fixed')
        for bad in [dict(handoff_schedule='bogus'),dict(predictive_policy='v2'),dict(handoff_schedule='predictive',camera_model='../x'),dict(handoff_schedule='predictive',camera_model='missing')]:
            try: options(root,bad);raise AssertionError('invalid option accepted')
            except ValueError:pass
        print('[PASS] all schedule/selection combinations and restricted model path')
        for i,(sch,sel) in enumerate((('fixed','broadcast'),('shadow','active'),('predictive','active'))):
            w=Worker();call,_,cfg,_,_=fixture_runtime(w)
            class Relay:
                def __init__(self,c):pass
                def close(self):pass
                def call(self,path,body=None):
                    if path=='/reset':return {}
                    if path=='/identities':return []
                    if path=='/handoff/reuse-capability':return dict(camera='c007',protocol=PROTOCOL)
                    if path=='/handoff/adaptive':return call(body)
                    raise AssertionError(path)
            args=SimpleNamespace(camera_model=p,camera_context=ctx,camera_selection=sel,handoff_schedule=sch,predictive_policy='v2',adaptive_target='both',adaptive_bandwidth_mbps=None,adaptive_ttl=15.,adaptive_threshold=.4,reid_interval=10)
            name=f'20261216_23000{i}';x=TrackingIntegration(runs/name,args,Relay,preflight=lambda _:None)
            try:
                for j in range(41):
                    f=1451+j;t=at(f);bbox=(900,440,960,550);x.observe_source(1,f,bbox,1920,1080)
                    gate=x.observe_predictive(1,f,t,bbox,1920,1080,True) if x.predictive else x.due(1,f)
                    if gate:x.source(1,f,t,np.zeros((50,60,3),np.uint8))
                x.finish()
            finally:x.close()
            r=d.run_details(runs,name);v=r['predictive_view'];s=r['summary'];assert not v['warnings'],v['warnings'];assert v['mode']==sch and v['groups']==(5 if sch!='predictive' else 3)
            assert v['performance']['source_reid_calls']==s['source_reid_calls']==w.calls and v['performance']['source_reuse_hits']==s['source_embedding_reuse_hits']
            assert v['performance']['resource_fetch_calls']+v['performance']['resource_cache_hits']==2*s['handoff_attempts']
            if sch=='fixed':assert v['counts']=={} and v['recent']=={}
            else:
                assert v['counts']['evaluated']==41 and v['counts']['actual_gates']==v['groups']
                assert all(set(e['acks'])==set(e['candidate_targets']) for e in v['recent']['share'] if e['actual_gate'])
                assert all(not e['acks'] for e in v['recent']['skip'] if not e['actual_gate'])
        print('[PASS] actual integrated runtime log projection, Fixed/Shadow/Predictive and source/cache accounting')
        v=PredictiveView();v.add(dict(kind='run_start',handoff_schedule={'mode':'predictive'}));e=dict(kind='predictive_handoff',frame_id=1,local_id=2,global_time=145.,decision='initial_share',reason='first',actual_gate=True,recommended_gate=True,candidate_targets=['c009'],freshness={});v.add(e)
        a=v.finish(None,True,0);assert a['recent']['all'][0]['acks']=={} and 'awaiting' in a['warnings'][0]
        v.add(dict(kind='handoff',frame_id=1,local_id=2,global_time=145.,target='c009',result={'outcome':'deferred','decision':{'mode':'defer'},'transmission':None,'source_reid_calls':0}));a=v.finish(None,True,0);assert a['recent']['all'][0]['acks']=={'c009':{'outcome':'deferred','mode':'defer','transmitted':False}} and a['performance']['accepted']==0 and a['performance']['source_reuse_hits'] is None
        assert not v.finish(None,False,0)['counts']
        print('[PASS] pending, excluded and deferred targets; missing metadata and unavailable log')
        report=dict(schema=1,profile='t2',effective=dict(INFERENCE_NUM_THREADS=2,NUM_STREAMS=1,INFERENCE_PRECISION_HINT='float32'))
        assert historical_config(runs/name) is None
        (runs/name/'integration_config.json').write_text(json.dumps(dict(run=name,cameras={c:report for c in ('c007','c006','c009')})))
        assert historical_config(runs/name)['cameras']['c007']['threads']==2
        commands=[];env={'MULTIEDGE_OV_PROFILE':'t2','MULTIEDGE_RESOURCE_CACHE':'1','MULTIEDGE_RPC_KEEPALIVE':'0','MULTIEDGE_RPC_DIAGNOSTICS':'0'}
        class Child:
            code=None
            def poll(self):return self.code
        child=Child()
        def run(argv,**kwargs):
            if argv[0]=='docker':return subprocess.CompletedProcess(argv,0,json.dumps(dict(env=env,compiled=report)))
            return subprocess.CompletedProcess(argv,0,'qdisc noqueue 0: root refcnt 2')
        def spawn(argv,**kw):commands.append(argv);return child
        ctl=Controller(root,run=run,spawn=spawn);assert deployment(ctl)['cameras']['c007']['compiled']['threads']==2
        server=d.ThreadingHTTPServer(('127.0.0.1',0),d.make_handler(runs,ROOT/'dashboard',ctl));th=threading.Thread(target=server.serve_forever,daemon=True);th.start();base=f'http://127.0.0.1:{server.server_port}'
        try:
            with urlopen(base+'/predictive.js') as res:assert res.status==200
            with urlopen(base+'/api/run?id='+name) as res:assert json.load(res)['predictive_config']['source']=='integration_config.json'
            data=dict(start=145,end=195,interval=10,target='both',benchmark=True,camera_model='example',camera_selection='broadcast',handoff_schedule='predictive',predictive_policy='v2')
            req=Request(base+'/api/control/start',data=json.dumps(data).encode(),headers={'Content-Type':'application/json','Origin':base,'X-MultiEdge-Control':'1'})
            with urlopen(req) as res:assert json.load(res)['job']['predictive_policy']=='v2'
            assert '--camera-model' in commands[-1] and '--handoff-schedule' in commands[-1]
            try:urlopen(base+'/api/deployment');raise AssertionError('deployment readback during run')
            except HTTPError as err:assert err.code==409
        finally:server.shutdown();server.server_close();th.join()
        print('[PASS] saved versus current compiled config, live API, job argv and idle-only readback')
    print('[OK] Integrated dashboard smoke tests passed')
if __name__=='__main__':main()
