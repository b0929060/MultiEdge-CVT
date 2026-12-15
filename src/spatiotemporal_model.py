"""Offline, GT-derived camera-pair priors. No GT identities in the runtime model."""
from __future__ import annotations
import csv
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median
from pathlib import Path

SOURCE = 'c007'
TARGETS = ('c006', 'c009')
CAMERAS = (SOURCE, *TARGETS)

@dataclass(frozen=True)
class Camera:
    fps: float
    offset: float
    frames: int
    width: int
    height: int

    def time(self, frame):
        return self.offset + (frame - 1) / self.fps

    def validate(self):
        if not math.isfinite(self.fps) or self.fps <= 0 or not math.isfinite(self.offset) or min(self.frames, self.width, self.height) < 1:
            raise ValueError('Invalid video metadata')


def integer(v):
    n = float(v)
    if not math.isfinite(n) or n != int(n):
        raise ValueError(f'Invalid integer: {v}')
    return int(n)


def read_observations(root, cameras):
    """Read MOT-style GT. Frame 1 corresponds to local time 0."""
    data = defaultdict(lambda: defaultdict(list))
    counts = Counter()
    for c in CAMERAS:
        meta = cameras[c]; meta.validate()
        seen = set()
        path = Path(root) / c / 'gt' / 'gt.txt'
        with path.open(encoding='utf-8-sig', newline='') as f:
            for line, r in enumerate(csv.reader(f), 1):
                if not r or not any(x.strip() for x in r): continue
                try:
                    if len(r) < 6: raise ValueError('Expected at least six MOT columns')
                    frame, gid = integer(r[0]), integer(r[1])
                    mark = float(r[6]) if len(r) > 6 else 1.0
                    if not math.isfinite(mark): raise ValueError('Invalid GT mark')
                    if gid < 0 or mark == 0: continue
                    if not 1 <= frame <= meta.frames: raise ValueError('Frame outside video')
                    x,y,w,h = map(float, r[2:6])
                    if not all(map(math.isfinite,(x,y,w,h))) or min(w,h) <= 0: raise ValueError('Invalid box')
                    if (frame,gid) in seen: raise ValueError('Duplicate frame/GT ID')
                    seen.add((frame,gid))
                    # Bottom-centre coordinates, clamped for boxes crossing image borders.
                    bx = min(1.,max(0.,(x+w/2)/meta.width))
                    by = min(1.,max(0.,(y+h)/meta.height))
                    data[gid][c].append((frame,meta.time(frame),bx,by)); counts[c]+=1
                except ValueError as e:
                    raise ValueError(f'{path}:{line}: {e}') from e
        if not counts[c]: raise ValueError(f'No valid GT observations: {path}')
    for tracks in data.values():
        for rows in tracks.values(): rows.sort()
    return data, dict(counts)


def zone(x,y):
    return f'r{min(2,max(0,int(y*3)))}c{min(2,max(0,int(x*3)))}'


def point(rows):
    return [median(r[2] for r in rows),median(r[3] for r in rows)]


def direction(rows, min_motion=.015):
    # Coarse tail displacement, not world-space velocity.
    dx=rows[-1][2]-rows[0][2]; dy=rows[-1][3]-rows[0][3]
    if math.hypot(dx,dy)<min_motion: return 'unknown'
    if abs(dx)>=abs(dy): return 'right' if dx>0 else 'left'
    return 'down' if dy>0 else 'up'


def visit(rows, meta, start, end, gap_s, margin_s):
    if len(rows)<3: return None,'short'
    if any(b[1]-a[1]>gap_s+1e-9 for a,b in zip(rows,rows[1:])): return None,'multiple_or_interrupted'
    if rows[0][1] < max(start,meta.offset)+margin_s or rows[-1][1] >= min(end,meta.time(meta.frames)+1/meta.fps)-margin_s:
        return None,'boundary_censored'
    return rows,'ok'


def quantile(values,p):
    if not values: return None
    v=sorted(values); i=(len(v)-1)*p; j=int(i)
    return round(v[j]+(v[min(j+1,len(v)-1)]-v[j])*(i-j),6)


def stats(rows, target, min_support):
    # Exclude ambiguous target visits from denominator; absent GT is unconfirmed, NOT a true negative.
    rows=[r for r in rows if r['target']==target]
    eligible=[r for r in rows if r['status'] in ('arrival','prior_only','not_observed')]
    arrivals=[r for r in eligible if r['status']=='arrival']
    gaps=[r['exit_to_entry_s'] for r in arrivals]
    return {'eligible_source_ids':len(eligible),'observed_arrivals':len(arrivals),
            'not_observed':sum(r['status']=='not_observed' for r in eligible),
            'prior_only':sum(r['status']=='prior_only' for r in eligible),
            'ambiguous_target':len(rows)-len(eligible),
            'observed_arrival_fraction':len(arrivals)/len(eligible) if eligible else None,
            'overlap_arrivals':sum(g<0 for g in gaps),
            'nonnegative_arrivals':sum(g>=0 for g in gaps),
            'exit_to_entry_s':{k:quantile(gaps,p) for k,p in [('min',0),('p10',.1),('median',.5),('p90',.9),('max',1)]},
            'source_entry_to_target_entry_s':{k:quantile([r['entry_to_entry_s'] for r in arrivals],p) for k,p in [('p10',.1),('median',.5),('p90',.9)]},
            'target_entry_zones':dict(sorted(Counter(r['target_entry_zone'] for r in arrivals).items())),
            'timing_support_ok':len(arrivals)>=min_support}


def build_model(data,cameras,*,train_start=0.,train_end=130.,test_start=145.,test_end=195.,gap_s=2.,margin_s=1.,min_support=5):
    params=(train_start,train_end,test_start,test_end,gap_s,margin_s)
    if not all(map(math.isfinite,params)) or not (train_start<train_end<=test_start-15<test_end-15) or gap_s<=0 or margin_s<0 or min_support<1:
        raise ValueError('Require ordered windows, >=15 s train/test guard, and valid parameters')
    for c in CAMERAS:
        cameras[c].validate()
        if train_end > cameras[c].time(cameras[c].frames)+1/cameras[c].fps:
            raise ValueError(f'Training end exceeds video coverage: {c}')
        if test_end > cameras[c].time(cameras[c].frames)+1/cameras[c].fps:
            raise ValueError(f'Test end exceeds video coverage: {c}')
    audit=Counter(); pairs=[]; source_zones=Counter(); source_directions=Counter()
    for gid,tracks in sorted(data.items()):
        if SOURCE not in tracks: continue
        audit['source_ids_total']+=1
        # Identity-group split: any observation outside train window excludes the whole ID.
        # Outside-window labels are used ONLY for this exclusion, never for estimated statistics.
        if any(not train_start<=r[1]<train_end for rows in tracks.values() for r in rows):
            audit['excluded_outside_train_identity']+=1; continue
        audit['source_ids_inside_train']+=1
        src,reason=visit(tracks[SOURCE],cameras[SOURCE],train_start,train_end,gap_s,margin_s)
        if src is None:
            audit['excluded_source_'+reason]+=1; continue
        audit['eligible_source_ids']+=1
        tail=src[-5:]; sx,sy=point(tail); sz=zone(sx,sy); sd=direction(tail)
        source_zones[sz]+=1; source_directions[sd]+=1
        for dst in TARGETS:
            row={'gt_id':gid,'source':SOURCE,'target':dst,'source_entry_s':round(src[0][1],6),
                 'source_exit_s':round(src[-1][1],6),'source_exit_x':round(sx,6),'source_exit_y':round(sy,6),
                 'source_exit_zone':sz,'source_tail_direction':sd,'source_boxes':len(src),
                 'status':'not_observed','target_entry_s':None,'target_exit_s':None,'target_entry_x':None,
                 'target_entry_y':None,'target_entry_zone':None,'exit_to_entry_s':None,'entry_to_entry_s':None}
            if dst in tracks:
                trg,reason=visit(tracks[dst],cameras[dst],train_start,train_end,gap_s,margin_s)
                if trg is None: row['status']='ambiguous_'+reason
                else:
                    tx,ty=point(trg[:5]); delta=trg[0][1]-src[0][1]
                    row.update(target_entry_s=round(trg[0][1],6),target_exit_s=round(trg[-1][1],6),
                               target_entry_x=round(tx,6),target_entry_y=round(ty,6),target_entry_zone=zone(tx,ty))
                    if delta<0: row['status']='prior_only'
                    else: row.update(status='arrival',exit_to_entry_s=round(trg[0][1]-src[-1][1],6),entry_to_entry_s=round(delta,6))
            pairs.append(row)
    model={'schema_version':1,'scenario':'S02','source':SOURCE,'targets':list(TARGETS),
           'scope':'pairwise observed GT appearances among three cameras, not direct road adjacency or all-vehicle probabilities',
           'split':{'train_start_s':train_start,'train_end_exclusive_s':train_end,'reserved_test_start_s':test_start,'reserved_test_end_s':test_end,
                    'guard_s':test_start-train_end,'identity_isolation':'exclude entire source ID if any labeled observation in any of the three cameras is outside train; outside-window labels used only for exclusion'},
           'clock':'official offset - manual offset + (frame_id-1)/video_fps',
           'cameras':{c:vars(cameras[c]) for c in CAMERAS},
           'settings':{'gap_s':gap_s,'boundary_margin_s':margin_s,'min_arrival_support':min_support,'grid':'3x3 bottom-centre, last/first up to 5 boxes; image-relative','direction_min_motion':.015},
           'audit':dict(audit),'source_exit_zones':dict(source_zones),'source_tail_directions':dict(source_directions),
           'routes':{c:stats(pairs,c,min_support) for c in TARGETS},
           'by_exit_zone':{z:{c:stats([r for r in pairs if r['source_exit_zone']==z],c,min_support) for c in TARGETS} for z in sorted(source_zones)},
           'by_exit_zone_direction':{f'{z}/{d}':{c:stats([r for r in pairs if r['source_exit_zone']==z and r['source_tail_direction']==d],c,min_support) for c in TARGETS} for z,d in sorted({(r['source_exit_zone'],r['source_tail_direction']) for r in pairs})},
           'safe_default':'broadcast; offline priors only, no route exclusion enabled'}
    return model,pairs
