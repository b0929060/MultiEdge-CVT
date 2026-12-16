"""Causal source-camera motion estimation and scheduling; no transport calls."""
from collections import deque
from dataclasses import dataclass
import math
from statistics import median


@dataclass(frozen=True)
class MotionState:
    local_id: int
    frame_id: int
    event_time: float
    position: tuple | None
    velocity: tuple | None
    direction: str
    zone: str | None
    history_count: int
    motion_state: str
    reliable: bool
    predicted_position: tuple | None
    boundary_time_proxy: float | None


class MotionEstimator:
    """One source stream; use its monotonically increasing video clock.

    Parameters are provisional engineering defaults, not fitted thresholds.
    Call observe on each detection, independently of the sharing gate.
    Call expire once per source frame, including frames without detections.
    """
    def __init__(self, history_size=5, min_observations=3, max_gap_frames=2,
                 horizon_s=1.0, expiration_s=10.0, min_speed=0.015,
                 min_alignment=0.7, max_tracks=4096):
        if not (3 <= min_observations <= history_size and max_gap_frames >= 1
                and max_tracks >= 1 and all(math.isfinite(v) and v > 0 for v in
                (horizon_s, expiration_s, min_speed)) and 0 < min_alignment <= 1):
            raise ValueError('Invalid motion configuration')
        self.history_size = history_size
        self.min_observations = min_observations
        self.max_gap_frames = max_gap_frames
        self.horizon_s = horizon_s
        self.expiration_s = expiration_s
        self.min_speed = min_speed
        self.min_alignment = min_alignment
        self.max_tracks = max_tracks
        self.history = {}
        self.last_cleanup = None

    def expire(self, event_time):
        if not math.isfinite(event_time):
            raise ValueError('Invalid video time')
        expired = [lid for lid, h in self.history.items()
                   if event_time - h[-1][1] > self.expiration_s]
        for lid in expired:
            del self.history[lid]
        self.last_cleanup = event_time
        return len(expired)

    def observe(self, local_id, frame_id, event_time, bbox, width, height):
        """Return a state for this observation. Invalid samples cannot predict."""
        def unavailable(reason):
            return MotionState(local_id, frame_id, event_time, None, None,
                               'unknown', None, len(self.history.get(local_id, ())),
                               reason, False, None, None)

        if not isinstance(frame_id, int) or frame_id < 1 or not math.isfinite(event_time):
            return unavailable('invalid_clock')
        h = self.history.get(local_id)
        if h and (frame_id <= h[-1][0] or event_time <= h[-1][1]):
            return unavailable('duplicate_or_reverse')
        if self.last_cleanup is None or event_time - self.last_cleanup >= 1.0:
            self.expire(event_time)
        try:
            x1, y1, x2, y2 = map(float, bbox)
            if not (all(map(math.isfinite, (x1,y1,x2,y2,width,height)))
                    and width > 0 and height > 0 and x2 > x1 and y2 > y1
                    and x2 > 0 and y2 > 0 and x1 < width and y1 < height):
                raise ValueError('invalid bbox')
            x = min(1., max(0., (x1+x2)/2/width))
            y = min(1., max(0., y2/height))
        except (ValueError, TypeError, OverflowError):
            self.history.pop(local_id, None)
            return unavailable('invalid_bbox')
        h = self.history.get(local_id)
        if h is not None and (frame_id-h[-1][0] > self.max_gap_frames
                              or event_time-h[-1][1] > self.expiration_s
                              or (width,height) != h[-1][4:6]):
            h.clear()
        if h is None:
            if len(self.history) >= self.max_tracks:
                oldest = min(self.history, key=lambda k: self.history[k][-1][1])
                del self.history[oldest]
            h = self.history[local_id] = deque(maxlen=self.history_size)
        h.append((frame_id,event_time,x,y,width,height))
        z = f'r{min(2,int(y*3))}c{min(2,int(x*3))}'
        def state(reason, velocity=None, direction='unknown', reliable=False,
                  predicted=None, boundary=None):
            return MotionState(local_id,frame_id,event_time,(x,y),velocity,direction,
                               z,len(h),reason,reliable,predicted,boundary)
        if len(h) < self.min_observations:
            return state('insufficient_history')
        rows = list(h)
        velocities = [((b[2]-a[2])/(b[1]-a[1]),(b[3]-a[3])/(b[1]-a[1]))
                      for a,b in zip(rows,rows[1:])]
        vx,vy = (median(v[0] for v in velocities), median(v[1] for v in velocities))
        speed = math.hypot(vx,vy)
        if not all(math.isfinite(s) for v in velocities for s in v):
            return state('invalid_velocity')
        if all(math.hypot(*v) < self.min_speed for v in velocities):
            return state('low_speed',(vx,vy))
        # Require every recent step to support the median direction; stops and
        # abrupt turns are intentionally treated as uncertain, not as safe skips.
        if speed < self.min_speed or any(
            math.hypot(*v) < self.min_speed or
            (v[0]*vx+v[1]*vy)/(math.hypot(*v)*speed) < self.min_alignment
            for v in velocities):
            return state('unstable_motion',(vx,vy))
        d = ('right' if vx>0 else 'left') if abs(vx)>=abs(vy) else ('down' if vy>0 else 'up')
        predicted = (x+vx*self.horizon_s,y+vy*self.horizon_s)
        times = []
        for pos, vel in ((x,vx),(y,vy)):
            if vel > 0: times.append((1-pos)/vel)
            elif vel < 0: times.append(-pos/vel)
        boundary = min(times) if times else None
        if boundary is not None and boundary > self.horizon_s:
            boundary = None
        return state('moving',(vx,vy),d,True,predicted,boundary)


# Stage 5.1.4b: independent counterfactual scheduler. No transport calls.
from dataclasses import asdict
import hashlib
import json
from src.camera_selection import ShadowSelector, close

SHADOW_POLICY = dict(version='predictive-shadow-v1', min_interval_s=.5,
                     max_refresh_s=2., lead_s=.5, freshness_s=2.)


CACHE_POLICY = dict(SHADOW_POLICY, version='predictive-cache-v2',
                    low_speed_border_margin=.05,
                    suppression_states=['low_speed', 'moving_nonoutward_no_boundary'])


def active_policy_hash(meta):
    """Fingerprint the configured rule and motion parameters, not the model/code."""
    fields={k:meta[k] for k in ('mode','schema_version','policy','motion_parameters','freshness_semantics')}
    return hashlib.sha256(json.dumps(fields,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class PredictiveShadow:
    """Shared v1 policy; predictive mode acts on its own real attempts/ACKs.
    In Shadow, virtual attempts are separate from fixed attempts. Only coincident actual
    accepted events can inform virtual freshness; even those are conditional
    on the hypothetical dispatch and runtime outcome being unchanged.
    """
    def __init__(self, args, targets):
        self.active = getattr(args, "handoff_schedule", "shadow") == "predictive"
        version = getattr(args, "predictive_policy", "v1")
        if version not in ("v1", "v2"):
            raise ValueError("unknown predictive policy")
        self.cache_aware = version == "v2"
        self.policy = CACHE_POLICY if self.cache_aware else SHADOW_POLICY
        self.motion = MotionEstimator()
        self.priors = ShadowSelector(args.camera_model, args.camera_context)
        self.targets = tuple(targets)
        self.interval = args.reid_interval
        self.ttl = args.adaptive_ttl
        self.tracks = {}

    def metadata(self):
        m = self.priors.metadata()
        meta = dict(mode='predictive' if self.active else 'shadow', schema_version=1,
                    policy=self.policy.copy(),
                    motion_parameters={k:getattr(self.motion,k) for k in (
                        'history_size','min_observations','max_gap_frames','horizon_s',
                        'expiration_s','min_speed','min_alignment','max_tracks')},
                    model_sha256=m['model_sha256'], model_compatible=m['model_compatible'],
                    model_error=m['model_error'],
                    freshness_semantics=('actual per-target acknowledged events; no remote cache query' if self.active
                                         else 'conditional acknowledged coincident events; no remote cache query'))
        if self.active:
            meta['policy_sha256']=active_policy_hash(meta)
        return meta

    def expire(self, t):
        self.motion.expire(t)
        for lid in list(self.tracks):
            if t-self.tracks[lid]['seen'] > self.motion.expiration_s:
                del self.tracks[lid]

    def observe(self, lid, frame, t, bbox, width, height, crop_valid, fixed_due, candidates):
        s = self.motion.observe(lid,frame,t,bbox,width,height)
        if lid not in self.tracks and len(self.tracks)>=self.motion.max_tracks:
            del self.tracks[min(self.tracks,key=lambda k:self.tracks[k]['seen'])]
        tr = self.tracks.setdefault(lid,dict(seen=t,last=None,last_time=None,actual={},virtual={},early=False))
        tr['seen']=t
        candidates=list(candidates)
        if not candidates or not set(candidates)<=set(self.targets):
            candidates=list(self.targets)
        last=tr['last']; age=None if last is None else t-tr['last_time']
        virtual_due=last is None or frame-last>=self.interval
        evidence={}; model=self.priors.model
        context=self.priors.context or {}
        camera=context.get('cameras',{}).get('c007',{})
        compatible=bool(model and close(t,camera['offset']+(frame-1)/camera['fps'])
                        and width==camera['width'] and height==camera['height'])
        outward=s.zone and s.direction in ('left','right','up','down') and {
            'left':s.zone.endswith('c0'),'right':s.zone.endswith('c2'),
            'up':s.zone.startswith('r0'),'down':s.zone.startswith('r2')}[s.direction]
        if compatible and s.reliable and outward:
            group=model['by_exit_zone_direction'].get(f'{s.zone}/{s.direction}',{})
            for target in candidates:
                r=group.get(target,{})
                if r.get('timing_support_ok'):
                    evidence[target]=dict(arrivals=r['observed_arrivals'],
                        signed_gap_p10=r['exit_to_entry_s']['p10'], overlap=r['overlap_arrivals'])
        # Negative historical gap can indicate early overlap, never a travel ETA.
        urgent=bool(s.boundary_time_proxy is not None and any(
            s.boundary_time_proxy+min(0.,v['signed_gap_p10'])<=SHADOW_POLICY['lead_s']
            for v in evidence.values()))
        if not urgent: tr['early']=False
        freshness={}
        for c in self.targets:
            a=tr['actual'].get(c); v=tr['virtual'].get(c)
            ack = a if self.active else v
            accepted=ack.get('accepted_time') if ack else None
            fresh=(accepted is not None and 0<=t-accepted<min(self.ttl,SHADOW_POLICY['freshness_s'])
                   and ack['outcome']==('accepted' if self.active else 'conditional_accepted'))
            freshness[c]=dict(actual=a,virtual=v,fresh_proxy=fresh)
        all_fresh=all(freshness[c]['fresh_proxy'] for c in candidates)
        # v2 adds only a bounded suppression branch to the v1 fallback.
        # Missing timing support is not itself evidence of safety. Require a
        # settled low-speed observation away from the image edge, or reliable
        # non-outward motion with no imminent boundary proxy.
        margin=CACHE_POLICY['low_speed_border_margin']
        low_risk=bool(s.position is not None and (
            (s.motion_state=='low_speed' and all(margin<=p<=1-margin for p in s.position))
            or (s.reliable and not outward and s.boundary_time_proxy is None)))
        cache_skip=bool(self.cache_aware and compatible and low_risk and all_fresh
                        and not urgent and age is not None
                        and SHADOW_POLICY['min_interval_s']<=age+1e-9<SHADOW_POLICY['max_refresh_s'])
        gate=False; reason='not_due'; decision='wait'
        if not crop_valid: decision='crop_rejected'; reason='invalid_crop'
        elif last is None: gate=True; decision='initial_share'; reason='first_valid_crop'
        elif cache_skip and virtual_due and (not s.reliable or not evidence):
            decision='skip_refresh'; reason='cache_aware_low_risk_freshness'
        elif not compatible or not s.reliable or not evidence:
            gate=virtual_due; decision='periodic_fallback' if gate else 'wait'; reason='insufficient_motion_or_timing'
            if self.active:
                reason=('model_or_clock_incompatible' if not compatible else
                        'motion_'+s.motion_state if not s.reliable else
                        'not_outward_zone' if not outward else 'insufficient_timing_support')
        elif age+1e-9>=SHADOW_POLICY['max_refresh_s']:
            gate=True; decision='periodic_fallback'; reason='max_refresh'
        elif age+1e-9<SHADOW_POLICY['min_interval_s']:
            decision='wait'; reason='min_interval'
        elif urgent and not tr['early']:
            gate=True; decision='predictive_share'; reason='boundary_proxy_with_timing_support'; tr['early']=True
        elif virtual_due:
            if set(evidence)==set(candidates) and all_fresh and not urgent:
                decision='skip_refresh'; reason=('actual_freshness_and_no_urgent_proxy' if self.active
                                                else 'conditional_freshness_and_no_urgent_proxy')
            else:
                gate=True; decision='keep_refresh'; reason='uncertain_or_stale_target'
        row=dict(schema_version=1,local_id=lid,frame_id=frame,global_time=t,
                 motion=asdict(s),fixed_due=bool(fixed_due),virtual_due=virtual_due,
                 crop_valid=bool(crop_valid),recommended_gate=gate,
                 actual_gate=bool(gate if self.active else fixed_due and crop_valid),decision=decision,reason=reason,
                 candidate_targets=candidates,timing_evidence=evidence,urgent_proxy=urgent,
                 virtual_last_attempt_frame=last,virtual_last_attempt_time=tr['last_time'],
                 freshness=freshness)
        if self.cache_aware:
            row.update(cache_suppression_eligible=cache_skip, cache_low_risk_motion=low_risk)
        if self.active:
            row.update(schedule_mode='predictive', scheduler_due=virtual_due,
                       scheduler_last_attempt_frame=last, scheduler_last_attempt_time=tr['last_time'],
                       unsupported_targets=[c for c in candidates if c not in evidence],
                       stale_targets=[c for c in candidates if not freshness[c]['fresh_proxy']])
            for field in ('virtual_due','virtual_last_attempt_frame','virtual_last_attempt_time'):
                row.pop(field)
            if gate:
                tr['pending']=set(candidates)
        if gate:
            tr['last']=frame; tr['last_time']=t
            for c in (() if self.active else candidates):
                prev=tr['virtual'].get(c,{})
                tr['virtual'][c]=dict(attempt_time=t,accepted_time=prev.get('accepted_time'),outcome='unknown_counterfactual')
        return row

    def feedback(self,lid,frame,t,target,result):
        tr=self.tracks.get(lid)
        if tr is None:
            if self.active: raise RuntimeError('predictive feedback has no scheduled track')
            return
        if self.active:
            if (tr['last']!=frame or tr['last_time']!=t or target not in tr.get('pending',set())):
                raise RuntimeError('predictive feedback does not match a scheduled dispatch')
            tr['pending'].remove(target)
        tx=result.get('transmission') or {}
        outcome=result['outcome']
        event_id=tx.get('event_id')
        previous=tr['actual'].get(target,{})
        tr['actual'][target]=dict(attempt_time=t,accepted_time=t if outcome=='accepted' else previous.get('accepted_time'),
                                  outcome=outcome,event_id=event_id)
        if self.active: return
        v=tr['virtual'].get(target)
        if tr['last']==frame and v and v['attempt_time']==t:
            tr['virtual'][target]=dict(attempt_time=t,accepted_time=t if outcome=='accepted' else v.get('accepted_time'),
                outcome='conditional_accepted' if outcome=='accepted' else 'conditional_'+outcome,
                event_id=event_id)
