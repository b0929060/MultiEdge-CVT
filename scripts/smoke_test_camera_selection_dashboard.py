"""Dashboard control, log projection and HTTP routes; no Docker or GPU required."""
import json
from pathlib import Path
import subprocess
import tempfile
import threading
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from dashboard_camera_selection import SelectionView, selection_options, model_catalog, DEFAULT_MODEL
from dashboard_control import Controller
import run_dashboard as d

CAMERAS=['c006','c009']

def start(mode):
    return dict(kind='run_start',targets=CAMERAS,camera_selection=dict(mode=mode,model_compatible=True,model_path='fixture',policy={'version':'shadow-v1'}),camera_context={'manual_offsets_s':{'c007':0}})

def handoff(frame,c,tx=True,accepted=True):
    return dict(kind='handoff',camera='c007',local_id=7,frame_id=frame,global_time=145+frame/10,target=c,result=dict(decision={'mode':'float32' if tx else 'defer'},outcome='accepted' if accepted else 'deferred',source_reid_calls=int(tx),transmission={'payload_bytes':100,'response':{}} if tx else None))

def decision(frame,mode,rec,actual,fallback=None,transmitted=None,accepted=None):
    return dict(kind='camera_selection',camera='c007',local_id=7,frame_id=frame,global_time=145+frame/10,candidate_targets=CAMERAS,recommended_targets=rec,actual_targets=actual,attempted_targets=actual,transmitted_targets=actual if transmitted is None else transmitted,accepted_targets=actual if accepted is None else accepted,excluded_targets=[c for c in CAMERAS if c not in rec],fallback_reason=fallback,reason='broadcast_fallback' if fallback else 'consistent_conditional_contrast_'+mode,current_zone='r1c2',direction='right',exit_proxy=not fallback,evidence={'route':{'c009':{'eligible_source_ids':8,'observed_arrivals':7}}})

def fixture(mode):
    actual=['c009'] if mode=='active' else CAMERAS
    rows=[start(mode),*[handoff(1,c) for c in actual]]
    if mode!='broadcast':rows.append(decision(1,mode,['c009'],actual))
    rows += [handoff(2,'c006',False,False),handoff(2,'c009')]
    if mode!='broadcast':rows.append(decision(2,mode,CAMERAS,CAMERAS,'unknown_direction',['c009'],['c009']))
    return rows

def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('invalid input accepted')

class Child:
    def poll(self):return None

def main():
    for mode in ('broadcast','shadow','active'):
        v=SelectionView()
        for row in fixture(mode):v.add(row)
        r=v.finish();c=r['counts'];assert not r['warnings'] and r['mode']==mode
        assert c['attempts']==(3 if mode=='active' else 4) and c['transmissions']==(2 if mode=='active' else 3)
        assert c['http_body_bytes']==(200 if mode=='active' else 300)
        if mode=='broadcast':assert c['decisions'] is None and not r['recent']
        else:
            assert c['decisions']==2 and c['candidate_attempts']==4 and c['narrowed_decisions']==1
            assert r['fallback_reasons']=={'unknown_direction':1} and r['recent'][0]['transmitted_targets']==['c009']
            assert c['filtered_attempts']==(1 if mode=='active' else 0)
            assert c['potential_body_bytes']==(100 if mode=='shadow' else None)
    v=SelectionView();v.add(start('shadow'));v.add(handoff(1,'c006'));assert v.finish()['warnings'] and not v.finish()['complete_groups']
    v.add(decision(1,'shadow',['c009'],CAMERAS));assert v.finish()['warnings'] and not v.finish()['recent']
    assert v.finish(log_available=False)['counts']['attempts'] is None
    assert SelectionView().finish()['mode']=='legacy/unknown'
    print('[PASS] Broadcast / Shadow / Active accounting, defer, fallback, incomplete log and invalid dispatch')
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);p=root/'results/spatiotemporal'/DEFAULT_MODEL;p.mkdir(parents=True);(p/'camera_model.json').write_text('{}')
        assert model_catalog(root)['models']==[DEFAULT_MODEL]
        for invalid in ('../x','C:/x','a/b','',None):reject(lambda:selection_options(root,{'camera_selection':'active','camera_model':invalid}))
        reject(lambda:selection_options(root,{'camera_selection':'active','camera_model':'missing'}));reject(lambda:selection_options(root,{'camera_selection':'invalid'}))
        calls=[]
        def run(argv,**kw):return subprocess.CompletedProcess(argv,0,'qdisc noqueue 0: root refcnt 2')
        def spawn(argv,**kw):calls.append(argv);return Child()
        cfg=dict(start=145,end=150,interval=10,target='both',benchmark=True,web_preview=False)
        for mode in ('broadcast','shadow','active'):
            ctl=Controller(root,run=run,spawn=spawn);job=ctl.start(dict(cfg,camera_selection=mode,offset7=0))['job'];argv=calls[-1]
            assert job['camera_selection']==mode and argv[argv.index('--camera-selection')+1]==mode
            assert ('--camera-model' in argv)==(mode!='broadcast') and argv[argv.index('--offset7')+1]=='0.0'
        ctl=Controller(root,run=run,spawn=spawn);assert ctl.start(cfg)['job']['camera_selection']=='broadcast'
        print('[PASS] Model catalog, restricted model IDs, actual controller argv and legacy control request')
        logs=root/'results/adaptive_tracking';logs.mkdir();ids={}
        for i,mode in enumerate(('broadcast','shadow','active')):
            run_id=f'20261216_16000{i}';ids[mode]=run_id;folder=logs/run_id;folder.mkdir();lines=fixture(mode)
            (folder/'adaptive_tracking.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in lines)+'{"partial":',encoding='utf-8')
            result=d.run_details(logs,run_id);view=result['camera_selection_view'];assert view['mode']==mode and view['counts']['attempts']==(3 if mode=='active' else 4)
            assert not view['warnings'] and result['partial_counts']['handoff_attempts']==view['counts']['attempts']
        server=d.ThreadingHTTPServer(('127.0.0.1',0),d.make_handler(logs,d.ROOT/'dashboard',Controller(root,run=run,spawn=spawn)));thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();base=f'http://127.0.0.1:{server.server_port}'
        try:
            with urlopen(base+'/api/camera-models') as response:assert json.load(response)['models']==[DEFAULT_MODEL]
            with urlopen(base+'/camera_selection.js') as response:assert b'cameraSelectionView' in response.read()
            with urlopen(base+'/api/run?id='+ids['active']) as response:assert json.load(response)['camera_selection_view']['counts']['filtered_attempts']==1
            with urlopen(base+'/') as response:assert b'ctl-camera-selection' in response.read()
            try:urlopen(Request(base+'/api/camera-models',headers={'Host':'evil.test'}));raise AssertionError('nonlocal host accepted')
            except HTTPError as exc:assert exc.code==403
            try:urlopen(Request(base+'/api/control/start',data=b'{}',headers={'Content-Type':'application/json'}));raise AssertionError('missing same-origin guard')
            except HTTPError as exc:assert exc.code==403
        finally:server.shutdown();server.server_close();thread.join()
        print('[PASS] Existing /api/run with partial-line protection, static asset, model API and loopback/same-origin guards')
    print('[OK] Camera selection dashboard smoke tests passed')

if __name__=='__main__':main()
