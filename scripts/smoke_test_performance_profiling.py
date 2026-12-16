"""Deterministic fixture and instrumentation tests (no GPU/Docker required)."""
import csv
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from analyze_performance import analyze,stats
from run_profiled_tracking import Recorder,instrument


def fixture(root):
    s=dict(adapter_wall_s=1,timing_scope='after_preflight',camera_selection={'mode':'active'},camera_context={},handoff_attempts=4,source_reid_calls=2,target_local_reid_calls=1,match_attempts=1,matched=1,unmatched=0,mode_float32=1,mode_int8=1,mode_jpeg=1,mode_defer=1,outcome_accepted=3,outcome_deferred=1,web_preview=False)
    rows=[dict(kind='run_start',targets=['c006','c009'],camera_selection=s['camera_selection'],camera_context={},run_id='fixture')]
    for f,c,m,calls,outcome in [(1,'c006','float32',1,'accepted'),(1,'c009','int8',1,'accepted'),(2,'c006','jpeg',0,'accepted'),(2,'c009','defer',0,'deferred')]:
        rows.append(dict(kind='handoff',camera='c007',target=c,frame_id=f,local_id=1,host_roundtrip_ms=30,result=dict(decision={'mode':m},outcome=outcome,source_reid_calls=calls,source_reid_ms=10 if calls else 0,transmission={'payload_bytes':100} if m!='defer' else None)))
    rows.append(dict(kind='match',camera='c006',frame_id=1,local_id=2,result={'matched':True}))
    (root/'adaptive_summary.json').write_text(json.dumps(s));(root/'adaptive_tracking.jsonl').write_text('\n'.join(map(json.dumps,rows)))
    with (root/'performance.csv').open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['camera','frame_id','tracking_ms','decode_ms','tracked_objects','gpu_allocated_mb','gpu_reserved_mb']); w.writerows([['c007',1,20,2,1,4,5],['c007',2,40,4,1,4,5],['c006',1,30,3,1,4,5],['c009',1,30,3,1,4,5]])
    return s


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);s=fixture(root);r=analyze(root)
        assert r['counts']['http_body_bytes']==300 and r['counts']['transmissions']==3
        assert r['source_reuse']['float32_int8_reuse_candidate_upper_bound']==1 and r['source_reuse']['hypothetical_source_calls']==1
        assert r['totals']['tracking']['total_ms']==120 and r['totals']['handoff_host_roundtrip']['total_ms']==120 and r['totals']['source_reid_reported']['total_ms']==20
        assert r['totals']['arithmetic_remaining_ms']==748 and stats([10,20])['p95_ms']==19.5
        s['handoff_attempts']=5;(root/'adaptive_summary.json').write_text(json.dumps(s))
        try: analyze(root)
        except ValueError as e: assert 'summary/log mismatch' in str(e)
        else: raise AssertionError('bad counts accepted')
        print('[PASS] timing scopes, mixed sharing modes, reuse bound, byte counts, malformed summary rejection')
    class Selector:
        def decide(self): return 1
    class Adapter:
        def __init__(self): self.call('c007','/reset')
        def due(self): return True
        def observe_source(self): pass
        def source(self): Selector().decide();mod.png_body(1);return self.call('c007','/handoff/adaptive')
        def extract(self,c): mod.png_body(1);return self.call(c,'/reid/local')
        def match(self,c): return self.call(c,'/match')
        def record(self): pass
        def finish(self): return self.call('c006','/identities')
        def call(self,c,path): return path
    mod=SimpleNamespace(TrackingIntegration=Adapter,png_body=lambda x:x); old=Adapter.source;rec=Recorder()
    with instrument(mod,rec,Selector):
        a=Adapter(); assert a.source()=='/handoff/adaptive';assert a.extract('c006')=='/reid/local';assert a.match('c006')=='/match';a.finish()
    r=rec.report();assert 'source > selector_decide' in r and 'source > png_body' in r and 'extract:c006 > rpc:c006:/reid/local' in r and 'match:c006 > rpc:c006:/match' in r
    assert not any('/reset' in k for k in r) and Adapter.source is old and not rec.ready
    assert r['source']['inclusive']['total_ms']>=r['source']['exclusive_of_instrumented_children']['total_ms']
    print('[PASS] nested timing, preflight exclusion, return-value parity, restore hooks')
    print('[OK] Performance profiling smoke tests passed')
if __name__=='__main__':main()
