"""Causal source-camera motion estimation; no sharing decisions or RPCs."""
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
