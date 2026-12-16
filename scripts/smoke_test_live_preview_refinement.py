"""Local synthetic regression for job-bound preview and bounded decision filters."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import urlopen
from http.server import ThreadingHTTPServer

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'scripts'))
from dashboard_control import Controller
from run_dashboard import live_preview_details, make_handler
from dashboard_camera_selection import SelectionView
from src.tracking_preview import TrackingPreview
import numpy as np

class Child:
    def __init__(self): self.code=None
    def poll(self): return self.code


def job_tests(root):
    root=Path(root); runs=root/'results/adaptive_tracking'; runs.mkdir(parents=True)
    children=[]; environments=[]
    def spawn(argv,**kw):
        children.append(Child()); environments.append(kw['env']); return children[-1]
    ctl=Controller(root,run=lambda *a,**k:SimpleNamespace(returncode=0,stdout='qdisc noqueue 0: root refcnt 2\n'),spawn=spawn)
    params=dict(start=145,end=195,interval=10,target='both',benchmark=True,web_preview=True)
    state=live_preview_details(runs,ctl)
    assert state['state']=='idle' and state['preview'] is None
    old=runs/'20261216_154932'; old.mkdir(); (old/'preview').mkdir()
    ctl.start(params); job=ctl.job['id']; env=environments[-1]
    assert env['MULTIEDGE_DASHBOARD_PREVIEW_JOB']==job
    assert live_preview_details(runs,ctl)['run_id'] is None
    # Exact binding beats lexicographic latest, including unrelated CLI runs.
    active=runs/'20261216_161427'; active.mkdir()
    unrelated=runs/'20991231_235959'; unrelated.mkdir()
    with patch.dict(os.environ,{'MULTIEDGE_DASHBOARD_PREVIEW_JOB':job}):
        preview=TrackingPreview(active,'test')
    assert ctl.preview_job()['run_id']==active.name
    assert live_preview_details(runs,ctl)['preview']['frames']=={}
    for c in ('c007','c006','c009'):
        preview.frame(c,1,145.,np.zeros((48,64,3),dtype=np.uint8),[],[])
    state=live_preview_details(runs,ctl)
    assert state['state']=='running' and state['run_id']==active.name
    assert set(state['preview']['frames'])=={'c007','c006','c009'}
    # Historical route still works but does not change the independent live binding.
    server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(runs,ROOT/'dashboard',ctl))
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    try:
        base=f'http://127.0.0.1:{server.server_port}'
        def get(path):
            with urlopen(base+path,timeout=5) as r:return json.load(r)
        assert get('/api/preview?id='+old.name)['id']==old.name
        assert get('/api/live-preview')['preview']['id']==active.name
        assert get('/api/run?id='+old.name)['id']==old.name
        assert get('/api/live-preview')['preview']['id']==active.name
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)
    (active/'adaptive_summary.json').write_text('{}',encoding='utf-8')
    children[-1].code=0
    state=live_preview_details(runs,ctl)
    assert state['state']=='exited_ok' and state['preview']['complete'] and state['preview']['frames']
    ctl.start(dict(params,web_preview=False))
    assert 'MULTIEDGE_DASHBOARD_PREVIEW_JOB' not in environments[-1]
    state=live_preview_details(runs,ctl)
    assert state['job_id']!=job and not state['enabled'] and state['preview'] is None
    children[-1].code=0
    ctl.start(params); new_job=ctl.job['id']; marker=root/'results/dashboard_control'/(new_job+'.preview-run')
    marker.write_text('../bad',encoding='ascii')
    assert live_preview_details(runs,ctl)['preview'] is None
    marker.write_text('20261216_161500',encoding='ascii')
    assert live_preview_details(runs,ctl)['preview'] is None
    new_run=runs/'20261216_161500';new_run.mkdir()
    with patch.dict(os.environ,{'MULTIEDGE_DASHBOARD_PREVIEW_JOB':new_job}):
        preview=TrackingPreview(new_run,'test2')
    assert live_preview_details(runs,ctl)['preview']['frames']=={}
    children[-1].code=1
    assert live_preview_details(runs,ctl)['state']=='failed'
    ctl.job['stop_requested']=True
    assert live_preview_details(runs,ctl)['state']=='stopped'
    print('[PASS] job binding, actual three-camera snapshots, independent history HTTP API, final frames, disabled/new/failed/stopped jobs and invalid marker')


def filter_tests():
    view=SelectionView();view.add(dict(kind='run_start',camera_selection={'mode':'active'}))
    for i in range(26):
        candidates=['c006','c009']; narrow=i==0; rec=['c009'] if narrow else candidates
        for c in rec:
            view.add(dict(kind='handoff',frame_id=i+1,local_id=1,target=c,result={'outcome':'accepted','transmission':{'payload_bytes':10}}))
        view.add(dict(kind='camera_selection',frame_id=i+1,local_id=1,global_time=145.36100000000002+i/10,
                      candidate_targets=candidates,recommended_targets=rec,actual_targets=rec,attempted_targets=rec,transmitted_targets=rec,
                      accepted_targets=rec,excluded_targets=['c006'] if narrow else [],fallback_reason=None if narrow else 'unknown_direction'))
    out=view.finish()
    assert len(out['recent'])==20 and len(out['recent_narrowed'])==1 and len(out['recent_fallback'])==20
    assert out['recent_narrowed'][0]['frame_id']==1 and out['recent'][0]['frame_id']==26
    assert out['counts']['decisions']==26 and out['counts']['attempts']==51 and out['counts']['filtered_attempts']==1
    assert out['counts']['http_body_bytes']==510 and out['complete_groups']
    print('[PASS] last 20 per decision category, older narrowed retained, original counts unchanged')

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:job_tests(tmp)
    filter_tests()
    print('[OK] Live preview refinement smoke tests passed')
