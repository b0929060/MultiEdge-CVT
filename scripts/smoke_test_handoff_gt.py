"""Synthetic fixture covers exact frame/event joins, ambiguity and integrity checks."""
import csv, json, sys, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.handoff_evaluation import evaluate

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);run=root/'run';run.mkdir();gt=root/'gt'
        def write(path,rows):
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('w',newline='',encoding='utf-8') as f: csv.writer(f).writerows(rows)
        write(gt/'c007/gt/gt.txt',[[10,1,0,0,10,10,1,-1,-1,-1],[11,2,20,0,10,10,1,-1,-1,-1]])
        write(gt/'c006/gt/gt.txt',[[20,1,0,0,10,10,1,-1,-1,-1],[21,2,20,0,10,10,1,-1,-1,-1],[22,1,0,0,10,10,1,-1,-1,-1],[23,1,0,0,10,10,1,-1,-1,-1]])
        write(gt/'c009/gt/gt.txt',[[30,1,0,0,10,10,1,-1,-1,-1]])
        fields='camera frame_id global_time local_id x1 y1 x2 y2'.split()
        write(run/'tracking_results.csv',[fields,['c007',10,1.0,7,0,0,10,10],['c007',11,1.1,8,20,0,30,10],
            ['c007',11,1.1,99,60,60,70,70],['c006',20,2,5,0,0,10,10],['c006',20,2,55,0,0,10,10],
            ['c006',21,2.1,6,20,0,30,10],['c006',22,2.2,5,0,0,10,10],['c006',23,2.3,9,0,0,10,10],['c009',30,3,10,0,0,10,10]])
        def hand(frame,lid,time,eid,target):
            return dict(kind='handoff',camera='c007',target=target,frame_id=frame,local_id=lid,global_time=time,
                result=dict(outcome='accepted',source_camera='c007',target_camera=target,global_id=f'r-c007-{lid}',decision={'mode':'int8'},
                    transmission={'event_id':eid,'response':{'event_id':eid,'accepted':True,'camera':target}}))
        def match(c,frame,lid,time,source=None,eid=None):
            result=dict(matched=source is not None,camera=c,local_id=lid)
            if source is not None:result.update(global_id=f'r-c007-{source}',event_id=eid,source_camera='c007',similarity=.5)
            return dict(kind='match',camera=c,frame_id=frame,local_id=lid,global_time=time,result=result)
        log=[{'kind':'run_start','run_id':'r','ttl':15},hand(10,7,1,'e1','c006'),hand(11,99,1.1,'e2','c009'),
            match('c006',20,5,2,7,'e1'),match('c006',21,6,2.1,7,'e1'),match('c006',22,5,2.2,7,'e1'),
            match('c006',23,9,2.3),match('c009',30,10,3,99,'e2')]
        (run/'adaptive_tracking.jsonl').write_text('\n'.join(map(json.dumps,log))+'\n',encoding='utf-8')
        summary=dict(handoff_attempts=2,outcome_accepted=2,match_attempts=5,matched=4,unmatched=1,unique_target_assignments=3)
        (run/'adaptive_summary.json').write_text(json.dumps(summary),encoding='utf-8')
        write(run/'global_id_mapping.csv',[['camera','local_id','global_id','event_id'],['c006',5,'r-c007-7','e1'],['c006',6,'r-c007-7','e1'],['c009',10,'r-c007-99','e2']])
        r=evaluate(run,gt,run/'evaluation')
        q=r['all_match_requests'];a=r['first_assignment_per_target_local_id']
        assert (q['correct'],q['wrong'],q['unknown'],q['unmatched'])==(2,1,1,1),q
        assert (a['correct'],a['wrong'],a['unknown'])==(1,1,1),a
        assert a['precision_verified']==.5 and a['precision_lower_bound']==1/3
        assert a['eligible_target_tracklets']==4 and a['observed_opportunity_recall_lower_bound']==.25
        assert r['frame_association']['c006']['gt_matched_boxes']==4
        print('[PASS] correct, wrong, unknown, unmatched and repeated requests')
        print('[PASS] exact local-frame association and one-to-one IoU')
        print('[PASS] unique assignment and opportunity metrics')
        assert (run/'evaluation/assignment_evaluation.csv').is_file()
        try:evaluate(run,gt,run/'evaluation')
        except FileExistsError:pass
        else:raise AssertionError('overwrote prior evaluation')
        print('[PASS] no overwrite of previous evaluation')
        summary['matched']=5;(run/'adaptive_summary.json').write_text(json.dumps(summary))
        try:evaluate(run,gt,run/'bad')
        except ValueError as exc:assert 'summary/log mismatch' in str(exc)
        else:raise AssertionError('accepted inconsistent summary')
        assert not (run/'bad').exists()
        print('[PASS] summary/log mismatch rejected before writing')
        summary['matched']=4;(run/'adaptive_summary.json').write_text(json.dumps(summary))
        write(run/'global_id_mapping.csv',[['camera','local_id','global_id','event_id']])
        try:evaluate(run,gt,run/'bad')
        except ValueError as exc:assert 'registry' in str(exc)
        else:raise AssertionError('accepted inconsistent registry')
        print('[PASS] registry mismatch rejected')
    print('[OK] GT handoff evaluation smoke test passed')
if __name__=='__main__':main()
