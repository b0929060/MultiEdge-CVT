"""Synthetic tests for Stage 5.1.4a (no GPU, Docker, or GT)."""
from pathlib import Path
import sys
import math
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.predictive_handoff import MotionEstimator


def observe(m, frame, x, y=.6, lid=1):
    return m.observe(lid,frame,(frame-1)/10+.061,
                     (x*1000-10,y*1000-20,x*1000+10,y*1000),1000,1000)


def main():
    m=MotionEstimator()
    for i in range(1,6): s=observe(m,i,.5-.02*(i-1))
    assert s.reliable and s.direction=='left' and s.zone=='r1c1'
    assert math.isclose(s.velocity[0],-.2,abs_tol=1e-9)
    assert math.isclose(s.predicted_position[0],.22,abs_tol=1e-9)
    assert s.boundary_time_proxy is None
    print('PASS constant velocity / causal prediction')
    s=observe(m,6,.44)
    assert not s.reliable and s.motion_state=='unstable_motion'
    print('PASS abrupt reversal')
    m=MotionEstimator()
    for i in range(1,6): s=observe(m,i,.5)
    assert s.motion_state=='low_speed' and not s.reliable and s.boundary_time_proxy is None
    print('PASS stationary')
    s=observe(m,9,.5)
    assert s.history_count==1 and not s.reliable
    assert observe(m,9,.6).motion_state=='duplicate_or_reverse'
    assert observe(m,8,.6).motion_state=='duplicate_or_reverse'
    assert len(m.history[1])==1
    assert observe(m,10,.8,lid=2).history_count==1
    assert len(m.history[1])==1
    print('PASS gap / duplicate / reverse / ID isolation')
    s=m.observe(1,10,.961,(0,0,0,10),1000,1000)
    assert s.motion_state=='invalid_bbox' and 1 not in m.history
    assert m.expire(20)==1 and not m.history
    print('PASS invalid bbox / expiration')
    m=MotionEstimator(max_tracks=2)
    for lid in range(3): observe(m,1,.5,lid=lid)
    assert len(m.history)==2
    m=MotionEstimator()
    for i in range(1,6): s=observe(m,i,.1-.02*(i-1))
    assert s.reliable and math.isclose(s.boundary_time_proxy,.1,abs_tol=1e-9)
    print('PASS bounded memory / boundary proxy')
    m=MotionEstimator()
    for i in range(1,20): s=observe(m,i,.8-.01*i)
    assert s.history_count==5
    s=m.observe(1,20,1.961,(20,20,30,40),2000,1000)
    assert s.history_count==1 and not s.reliable
    print('PASS bounded history / resolution change')
    print('Stage 5.1.4a: all 7 checks passed')


if __name__=='__main__': main()
