"""Offline Stage 5.2a profiling. Reads completed adaptive runs; never changes them."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import statistics

CAMERAS = ('c007', 'c006', 'c009')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    x = float(value)
    require(math.isfinite(x) and x >= 0, f'invalid nonnegative measurement: {value}')
    return x


def stats(values):
    a = sorted(number(v) for v in values)
    if not a:
        return dict(count=0, total_ms=0., mean_ms=None, p50_ms=None, p95_ms=None, max_ms=None)
    def percentile(p):
        i = (len(a)-1)*p; j = int(i)
        return a[j] + (a[min(j+1,len(a)-1)]-a[j])*(i-j)
    return dict(count=len(a), total_ms=math.fsum(a), mean_ms=statistics.mean(a),
                p50_ms=percentile(.5), p95_ms=percentile(.95), max_ms=a[-1])


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def read_log(path):
    with path.open(encoding='utf-8-sig') as f:
        for i, line in enumerate(f, 1):
            if not line.strip(): continue
            try: r = json.loads(line)
            except ValueError as e: raise ValueError(f'{path.name}:{i}: invalid JSON') from e
            require(isinstance(r, dict), f'{path.name}:{i}: invalid record')
            yield r


def analyze(run):
    run = Path(run)
    s = read_json(run/'adaptive_summary.json')
    wall = number(s['adapter_wall_s']); require(wall > 0, 'zero adapter wall time')
    require(s['timing_scope']=='after_preflight', 'unexpected wall-time scope')
    frames = defaultdict(list); frame_keys = set()
    with (run/'performance.csv').open(encoding='utf-8-sig', newline='') as f:
        rd = csv.DictReader(f)
        require(set(('camera','frame_id','tracking_ms','decode_ms','tracked_objects','gpu_allocated_mb','gpu_reserved_mb')) <= set(rd.fieldnames or []), 'performance.csv schema mismatch')
        for r in rd:
            c = r['camera']; k=(c,int(r['frame_id']))
            require(c in CAMERAS and k not in frame_keys and k[1]>0, f'invalid/duplicate frame: {k}')
            frame_keys.add(k)
            frames[c].append({name:number(r[name]) for name in ('tracking_ms','decode_ms','tracked_objects','gpu_allocated_mb','gpu_reserved_mb')})
    require(set(frames)==set(CAMERAS), 'missing camera frame records')
    per_frame = {}
    for c in CAMERAS:
        a = frames[c]
        per_frame[c] = dict(frames=len(a), tracking=stats(r['tracking_ms'] for r in a),
            tracking_exclude_first20=stats(r['tracking_ms'] for r in (a[20:] or a)),
            decode=stats(r['decode_ms'] for r in a), tracked_box_observations=sum(r['tracked_objects'] for r in a),
            sampled_gpu_allocated_peak_mb=max(r['gpu_allocated_mb'] for r in a),
            sampled_gpu_reserved_peak_mb=max(r['gpu_reserved_mb'] for r in a))
    counts = Counter(); modes = Counter(); outcomes = Counter(); groups=defaultdict(dict)
    route_stats = defaultdict(lambda: defaultdict(list)); route_counts=defaultdict(Counter)
    matches=defaultdict(Counter); seen_matches=set(); start=None
    for r in read_log(run/'adaptive_tracking.jsonl'):
        kind=r['kind']
        if kind=='run_start':
            require(start is None, 'duplicate run_start'); start=r; continue
        require(start is not None, 'events before run_start')
        if kind=='handoff':
            c=r['target']; k=(r['frame_id'],r['local_id']); result=r['result']; mode=result['decision']['mode']; outcome=result['outcome']
            require(r['camera']=='c007' and c in start['targets'] and ('c007',int(k[0])) in frame_keys and c not in groups[k], f'invalid/duplicate handoff {k}/{c}')
            calls=result['source_reid_calls']; require(type(calls) is int and calls in (0,1), 'invalid source call count')
            require(not (mode=='jpeg' and calls), 'JPEG source Re-ID violation')
            rt=number(r['host_roundtrip_ms']); src=number(result['source_reid_ms']) if calls else None
            groups[k][c]=(calls,mode); counts['attempts']+=1; counts['source_reid_calls']+=calls
            modes[mode]+=1; outcomes[outcome]+=1
            rc=route_counts[c]; rc['attempts']+=1; rc['source_reid_calls']+=calls; rc['accepted']+=outcome=='accepted'
            for label in ('all',mode):
                route_stats[(c,label)]['host_roundtrip'].append(rt)
                if calls:
                    route_stats[(c,label)]['source_reid_reported'].append(src)
                    # A difference is not pure network latency; scopes may differ.
                    if rt>=src: route_stats[(c,label)]['roundtrip_minus_source_reported_nonnegative'].append(rt-src)
            tx=result.get('transmission')
            if tx is not None:
                b=tx['payload_bytes']; require(type(b) is int and b>=0,'invalid payload bytes')
                for ct in (counts,rc): ct['transmissions']+=1;ct['http_body_bytes']+=b
        elif kind=='match':
            c=r['camera']; k=(c,r['frame_id'],r['local_id'])
            require(c in start['targets'] and (c,int(k[1])) in frame_keys and k not in seen_matches,'invalid/duplicate match')
            seen_matches.add(k); counts['match_attempts']+=1; m=matches[c];m['attempts']+=1
            key='matched' if r['result'].get('matched') else 'unmatched'; counts[key]+=1;m[key]+=1
    require(start is not None,'missing run_start')
    for k in ('attempts','source_reid_calls','match_attempts','matched','unmatched','transmissions','http_body_bytes'): counts[k]+=0
    for k, sk in [('attempts','handoff_attempts'),('source_reid_calls','source_reid_calls'),('match_attempts','match_attempts'),('matched','matched'),('unmatched','unmatched')]:
        require(counts[k]==s.get(sk,0),f'summary/log mismatch: {sk}')
    for prefix, ct in [('mode_',modes),('outcome_',outcomes)]:
        actual={k[len(prefix):]:v for k,v in s.items() if k.startswith(prefix) and v!=0}
        require(actual==dict(ct),f'summary/log mismatch: {prefix}')
    require(start['camera_selection']==s['camera_selection'] and start.get('camera_context')==s.get('camera_context'),'run metadata mismatch')
    duplicate=sum(max(0,sum(v[0] for v in rr.values())-1) for rr in groups.values())
    extraction_groups=sum(any(v[0] for v in rr.values()) for rr in groups.values())
    # Only Float32/Int8 groups count as eligible for a speculative same-crop reuse bound.
    compatible=sum(max(0,sum(v[0] for v in rr.values() if v[1] in ('float32','int8'))-1) for rr in groups.values())
    source_times=[v for (c,mode),r in route_stats.items() if mode=='all' for v in r['source_reid_reported']]
    handoff_times=[v for (c,mode),r in route_stats.items() if mode=='all' for v in r['host_roundtrip']]
    tracking_ms=sum(r['tracking']['total_ms'] for r in per_frame.values()); decode_ms=sum(r['decode']['total_ms'] for r in per_frame.values())
    nf=len(frame_keys); target_calls=s.get('target_local_reid_calls',0)
    host_path=run/'host_profile.json'; host=None
    if host_path.exists():
        host=read_json(host_path)
        require(host['schema_version']==1 and host['run']==run.name and host['adapter_run_id']==start['run_id'],'host profile belongs to a different run')
        require(host['completed'] is True,'incomplete host profile')
    return dict(schema_version=1, run=run.name, selection_mode=s['camera_selection']['mode'], metadata=s,
        frames=per_frame, counts=dict(counts,source_groups=len(groups),target_local_reid_calls=target_calls,total_reid_calls=target_calls+counts['source_reid_calls']), modes=dict(modes),outcomes=dict(outcomes),matches={c:dict(matches[c]) for c in start['targets']},
        source_reuse=dict(groups_with_source_extraction=extraction_groups, repeated_source_calls_same_frame_local_id=duplicate,
            float32_int8_reuse_candidate_upper_bound=compatible, hypothetical_source_calls=counts['source_reid_calls']-compatible,
            hypothetical_source_reduction_fraction=compatible/counts['source_reid_calls'] if counts['source_reid_calls'] else None),
        route_counts={c:dict(route_counts[c]) for c in start['targets']}, route_timing={c:{m:{k:stats(v) for k,v in t.items()} for (cc,m),t in route_stats.items() if cc==c} for c in start['targets']},
        totals=dict(processed_frames=nf,adapter_wall_s=wall,frames_per_adapter_second=nf/wall,
            tracking=stats(r['tracking_ms'] for a in frames.values() for r in a),decode=stats(r['decode_ms'] for a in frames.values() for r in a),
            source_reid_reported=stats(source_times),handoff_host_roundtrip=stats(handoff_times),
            recorded_disjoint_host_scopes_ms=tracking_ms+decode_ms+math.fsum(handoff_times),
            arithmetic_remaining_ms=wall*1000-tracking_ms-decode_ms-math.fsum(handoff_times)),
        host_profile=host,notes=['CSV tracking_ms is combined YOLO+ByteTrack+GPU synchronization, not full frame time.',
          'Frame CSV sums include initial frames. Adapter wall includes other work; arithmetic remainder is not an isolated stage.',
          'source_reid_ms is nested inside handoff roundtrip; do not add both. Roundtrip excludes PNG preparation and log write.',
          'Target local Re-ID count comes from summary; original logs do not time the host extract/match calls.',
          'Same-frame same-local-ID reuse is a candidate upper bound, not a verified optimization or latency saving.',
          'HTTP body bytes are not wire bytes. frames_per_adapter_second uses a different clock scope from printed Aggregate FPS.',
          'No GT accuracy or causal performance claim from these counters.'])


def write_json(path, obj):
    with path.open('x',encoding='utf-8') as f:
        json.dump(obj,f,indent=2,allow_nan=False);f.write('\n')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run-dir',type=Path,nargs='+',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        reports=[analyze(r) for r in a.run_dir]; require(len({r['run'] for r in reports})==len(reports),'duplicate run names')
        a.output.mkdir(parents=True,exist_ok=False)
        for r in reports: write_json(a.output/(r['run']+'_profile.json'),r)
        fields=['run','selection_mode','web_preview','processed_frames','adapter_wall_s','frames_per_adapter_second','tracking_total_ms','decode_total_ms','handoff_roundtrip_total_ms','source_reid_reported_total_ms','source_reid_calls','target_local_reid_calls','source_reuse_candidate_calls','http_body_bytes','instrumented']
        rows=[]
        for r in reports:
            t=r['totals'];c=r['counts']; rows.append(dict(run=r['run'],selection_mode=r['selection_mode'],web_preview=r['metadata']['web_preview'],processed_frames=t['processed_frames'],adapter_wall_s=t['adapter_wall_s'],frames_per_adapter_second=t['frames_per_adapter_second'],tracking_total_ms=t['tracking']['total_ms'],decode_total_ms=t['decode']['total_ms'],handoff_roundtrip_total_ms=t['handoff_host_roundtrip']['total_ms'],source_reid_reported_total_ms=t['source_reid_reported']['total_ms'],source_reid_calls=c['source_reid_calls'],target_local_reid_calls=c['target_local_reid_calls'],source_reuse_candidate_calls=r['source_reuse']['float32_int8_reuse_candidate_upper_bound'],http_body_bytes=c.get('http_body_bytes',0),instrumented=r['host_profile'] is not None))
        with (a.output/'run_overview.csv').open('x',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
        with (a.output/'host_phases.csv').open('x',encoding='utf-8-sig',newline='') as f:
            keys=['run','phase','count','inclusive_total_ms','inclusive_mean_ms','inclusive_p95_ms','exclusive_total_ms','errors']
            w=csv.DictWriter(f,fieldnames=keys);w.writeheader()
            for r in reports:
                if r['host_profile'] is None: continue
                for name,v in r['host_profile']['phases'].items():
                    i=v['inclusive']; w.writerow(dict(run=r['run'],phase=name,count=i['count'],inclusive_total_ms=i['total_ms'],inclusive_mean_ms=i['mean_ms'],inclusive_p95_ms=i['p95_ms'],exclusive_total_ms=v['exclusive_of_instrumented_children']['total_ms'],errors=v['errors']))
        print(json.dumps(rows,indent=2,allow_nan=False));print('Saved:',a.output)
    except (OSError,ValueError,TypeError,KeyError) as e: p.exit(1,f'Profiling failed: {e}\n')

if __name__=='__main__': main()
