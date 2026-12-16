"""Stage 5.1.3a: causal, descriptive camera priors; shadow only."""
from collections import deque
import hashlib
import json
import math
from pathlib import Path
from statistics import median

CAMERAS = ('c007', 'c006', 'c009')
TARGETS = CAMERAS[1:]
POLICY = dict(version='shadow-v1', history=5, max_gap_frames=2,
              min_eligible=5, min_motion=.015, route_margin=.25,
              zone_margin=.35, direction_margin=.50, winner_min_fraction=.60)
CLOCK = 'official offset - manual offset + (frame_id-1)/video_fps'
GRID = '3x3 bottom-centre, last/first up to 5 boxes; image-relative'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def close(a, b):
    return finite(a) and finite(b) and abs(a-b) <= 1e-6


def stats_view(s):
    keys = ('eligible_source_ids','observed_arrivals','prior_only','not_observed',
            'ambiguous_target','overlap_arrivals','nonnegative_arrivals')
    require(all(type(s[k]) is int and s[k] >= 0 for k in keys), 'invalid support counts')
    n,a,p,u,_,over,non = (s[k] for k in keys)
    require(n==a+p+u and a==over+non, 'inconsistent support counts')
    f=s['observed_arrival_fraction']
    require(close(f,a/n) if n else f is None, 'inconsistent arrival fraction')
    require(type(s['timing_support_ok']) is bool, 'invalid timing support')
    return {**{k:s[k] for k in keys},'observed_arrival_fraction':f,
            'timing_support_ok':s['timing_support_ok'], 'exit_to_entry_s':s['exit_to_entry_s']}


def validate(model, context):
    require(model['schema_version']==1 and model['scenario']==context['scenario']=='S02', 'schema/scenario mismatch')
    require(model['source']=='c007' and set(model['targets'])==set(TARGETS), 'camera mismatch')
    require(model['clock']==CLOCK, 'clock mismatch')
    settings=model['settings']
    require(settings['grid']==GRID and close(settings['direction_min_motion'],POLICY['min_motion']), 'geometry mismatch')
    support=settings['min_arrival_support']
    require(type(support) is int and support>=1, 'invalid model minimum support')
    for c in CAMERAS:
        for k in ('fps','offset','frames','width','height'):
            require(close(model['cameras'][c][k],context['cameras'][c][k]), f'{c} {k} mismatch')
            if k!='offset': require(model['cameras'][c][k]>0,f'{c} invalid {k}')
        for k in ('manual_offsets_s','official_offsets_s'):
            require(close(model[k][c],context[k][c]), f'{c} {k} mismatch')
        require(close(context['official_offsets_s'][c]-context['manual_offsets_s'][c],context['cameras'][c]['offset']), 'effective offset mismatch')
    split=model['split']
    a,b=split['train_start_s'],split['train_end_exclusive_s']
    start,end=context['start_s'],context['end_s']
    require(all(finite(x) for x in (a,b,start,end)) and a<b<=start-15<end-15, 'training/evaluation windows overlap or guard <15s')
    require(model['timestamp_sha256']==context['timestamp_sha256'], 'timestamp file hash mismatch')
    groups=[model['routes'],*model['by_exit_zone'].values(),*model['by_exit_zone_direction'].values()]
    for group in groups:
        require(set(group)==set(TARGETS),'incomplete route group')
        for s in group.values():
            v=stats_view(s)
            require(v['timing_support_ok']==(v['observed_arrivals']>=support), 'timing support mismatch')
            q=v['exit_to_entry_s']
            require(set(q)=={'min','p10','median','p90','max'},'invalid timing schema')
            vals=[q[k] for k in ('min','p10','median','p90','max')]
            require((all(finite(x) for x in vals) and vals==sorted(vals)) if v['observed_arrivals'] else all(x is None for x in vals),'invalid timing quantiles')


def zone(x,y):
    return f'r{min(2,int(y*3))}c{min(2,int(x*3))}'


def direction(rows):
    dx=rows[-1][1]-rows[0][1]; dy=rows[-1][2]-rows[0][2]
    if math.hypot(dx,dy)<POLICY['min_motion']: return 'unknown'
    return ('right' if dx>0 else 'left') if abs(dx)>=abs(dy) else ('down' if dy>0 else 'up')


class ShadowSelector:
    def __init__(self, path, context):
        self.context=context
        self.model=None; self.error=None; self.sha256=None; self.schema=None
        self.history={}; self.last_cleanup=0
        self.path=str(path)
        try:
            raw=Path(path).read_bytes(); self.sha256=hashlib.sha256(raw).hexdigest()
            model=json.loads(raw.decode('utf-8-sig'),parse_constant=lambda x: (_ for _ in ()).throw(ValueError('nonfinite JSON')))
            self.schema=model['schema_version']; validate(model,context); self.model=model
        except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError) as exc:
            self.error=f'{type(exc).__name__}: {exc}'

    def metadata(self):
        return dict(mode='shadow', model_path=self.path, model_sha256=self.sha256,
                    model_schema_version=self.schema, model_compatible=self.model is not None,
                    model_error=self.error, policy=POLICY.copy())

    def observe(self,lid,frame,bbox,width,height):
        if frame-self.last_cleanup>=100:
            self.history={k:v for k,v in self.history.items() if frame-v[-1][0]<=100}
            self.last_cleanup=frame
        try:
            x1,y1,x2,y2=map(float,bbox)
            require(width>0 and height>0 and all(map(math.isfinite,(x1,y1,x2,y2))) and x2>x1 and y2>y1,'invalid observation')
            if self.model and (width!=self.context['cameras']['c007']['width'] or height!=self.context['cameras']['c007']['height']):
                self.history.pop(lid,None); return
            x=min(1.,max(0.,(x1+x2)/2/width)); y=min(1.,max(0.,y2/height))
        except (ValueError,TypeError,OverflowError):
            self.history.pop(lid,None); return
        h=self.history.setdefault(lid,deque(maxlen=POLICY['history']))
        if h and not 0<frame-h[-1][0]<=POLICY['max_gap_frames']: h.clear()
        h.append((frame,x,y))

    def decide(self,lid,frame,event_time,targets):
        candidates=list(targets)
        row=dict(candidate_targets=candidates,recommended_targets=candidates.copy(),
                 actual_targets=candidates.copy(), excluded_targets=[], reason='broadcast_fallback',
                 fallback_reason=None, current_zone=None, tail_zone_proxy=None, direction=None,
                 history_frames=[], evidence={}, exit_proxy=False, policy_version=POLICY['version'])
        def fallback(reason):
            row['fallback_reason']=reason; return row
        if not self.model: return fallback('model_unavailable_or_incompatible')
        if set(candidates)!=set(TARGETS): return fallback('fixed_target_configuration')
        m=self.context['cameras']['c007']
        if not close(event_time,m['offset']+(frame-1)/m['fps']): return fallback('event_clock_mismatch')
        if event_time<self.model['split']['train_end_exclusive_s']+15: return fallback('outside_guard')
        h=list(self.history.get(lid,()))
        row['history_frames']=[v[0] for v in h]
        row['evidence']['route']={c:stats_view(self.model['routes'][c]) for c in candidates}
        if len(h)<POLICY['history'] or h[-1][0]!=frame: return fallback('insufficient_recent_history')
        x,y=median(v[1] for v in h),median(v[2] for v in h)
        z=zone(x,y); current=zone(*h[-1][1:]); d=direction(h)
        row.update(current_zone=current,tail_zone_proxy=z,direction=d,bottom_center=[h[-1][1],h[-1][2]],tail_median=[x,y])
        zg=self.model['by_exit_zone'].get(z); dg=self.model['by_exit_zone_direction'].get(f'{z}/{d}')
        if zg: row['evidence']['zone']={c:stats_view(zg[c]) for c in candidates}
        if dg: row['evidence']['zone_direction']={c:stats_view(dg[c]) for c in candidates}
        if d=='unknown': return fallback('unknown_direction')
        # Outer third aligned with observed travel, not a claim of physical exit.
        outward={'left':z.endswith('c0'),'right':z.endswith('c2'),'up':z.startswith('r0'),'down':z.startswith('r2')}[d]
        if not outward or current!=z or zone(*h[-2][1:])!=z: return fallback('weak_exit_zone_proxy')
        row['exit_proxy']=True
        if not zg or not dg: return fallback('missing_conditional_evidence')
        winners=[]
        for level,margin in [('route',POLICY['route_margin']),('zone',POLICY['zone_margin']),('zone_direction',POLICY['direction_margin'])]:
            s=row['evidence'][level]
            if any(s[c]['eligible_source_ids']<POLICY['min_eligible'] for c in candidates): return fallback('insufficient_'+level+'_denominator')
            ranked=sorted(candidates,key=lambda c:s[c]['observed_arrival_fraction'],reverse=True)
            win,lose=ranked; w,l=s[win],s[lose]
            if (w['observed_arrivals']<max(POLICY['min_eligible'],self.model['settings']['min_arrival_support']) or
                w['observed_arrival_fraction']<POLICY['winner_min_fraction'] or
                w['observed_arrival_fraction']-l['observed_arrival_fraction']<margin): return fallback('weak_'+level+'_contrast')
            winners.append(win)
        if len(set(winners))!=1: return fallback('conflicting_evidence_levels')
        win=winners[0]; lose=next(c for c in candidates if c!=win)
        # Preserve any locally observed arrival, including overlap. Prior-only remains a logged risk.
        if any(row['evidence'][k][lose]['observed_arrivals']>0 for k in ('zone','zone_direction')): return fallback('alternative_observed_arrival')
        row.update(recommended_targets=[win],excluded_targets=[lose],reason='consistent_conditional_contrast_shadow_only')
        return row
