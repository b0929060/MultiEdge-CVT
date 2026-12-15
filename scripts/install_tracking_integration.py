"""Guarded opt-in changes to the existing tracking script; no replacement of teammate code."""
import argparse
from pathlib import Path
import textwrap

ROOT=Path(__file__).resolve().parents[1]

def transform(s):
    def replace(old,new):
        nonlocal s
        if s.count(old)!=1: raise ValueError('Unexpected baseline anchor: '+repr(old[:100]))
        s=s.replace(old,new,1)
    replace('args = parser.parse_args()', '''parser.add_argument("--adaptive", action="store_true")
parser.add_argument("--adaptive-target", choices=["both", "c006", "c009"], default="both")
parser.add_argument("--adaptive-bandwidth-mbps", type=float, default=None)
parser.add_argument("--adaptive-ttl", type=float, default=15.0)
parser.add_argument("--adaptive-threshold", type=float, default=0.4)
args = parser.parse_args()
if args.adaptive:
    import math
    if args.adaptive_bandwidth_mbps is not None and (not math.isfinite(args.adaptive_bandwidth_mbps) or args.adaptive_bandwidth_mbps <= 0):
        parser.error("adaptive bandwidth must be positive")
    if not (0 < args.adaptive_ttl <= 3600 and -1 <= args.adaptive_threshold <= 1):
        parser.error("invalid adaptive TTL or threshold")''')
    replace('"multicam_tracking" / run_name','("adaptive_tracking" if args.adaptive else "multicam_tracking") / run_name')
    replace('reid_model = VehicleReID(\n    ROOT / "models" / "vehicle_reid.onnx"\n)', '''integration = None
if args.adaptive:
    from src.tracking_integration import TrackingIntegration
    integration = TrackingIntegration(OUTPUT, args)
    reid_model = None
else:
    reid_model = VehicleReID(
        ROOT / "models" / "vehicle_reid.onnx"
    )''')
    replace('''            if cache.should_extract(
                local_id,
                index + 1
            ):''','''            if (integration.due(local_id, index + 1)
                if integration is not None and camera == "c007"
                else cache.should_extract(local_id, index + 1)) :''')
    start='                    reid_start = time.perf_counter()'
    end='            cx = (x1 + x2) / 2'
    if s.count(start)!=1 or s.count(end)!=1: raise ValueError('Unexpected feature extraction block')
    a=s.index(start); b=s.index(end,a)
    block=s[a:b].rstrip('\n')
    old='''                    feature = reid_model.extract(
                        crop
                    )'''
    if block.count(old)!=1 or 'cache.update(' not in block or 'feature_events.append(' not in block: raise ValueError('Unexpected extraction implementation')
    block=block.replace(old,'''                    feature = (integration.extract(camera, crop)
                               if integration is not None else reid_model.extract(crop))''')
    block+='''
                    if integration is not None:
                        integration.match(camera, local_id, index + 1, float(global_time), cache.get_embedding(local_id))'''
    s=s[:a]+'''                    if integration is not None and camera == "c007":
                        source_times = integration.source(local_id, index + 1, float(global_time), crop)
                        stream["reid_count"] += len(source_times)
                        stream["reid_times"].extend(source_times)
                    else:
'''+textwrap.indent(block,'    ')+'\n\n'+s[b:]
    # Preserve original benchmark summary and CSVs; finish after normal tracking loop.
    replace('    cv2.destroyAllWindows()','''    cv2.destroyAllWindows()

if integration is not None:
    try:
        integration.finish()
    finally:
        integration.close()''')
    compile(s,'track_multicam_online.py','exec')
    return s

def main():
    p=argparse.ArgumentParser(); p.add_argument('--check',action='store_true'); args=p.parse_args()
    path=ROOT/'scripts/track_multicam_online.py'
    source=path.read_text(encoding='utf-8')
    new=transform(source)
    if not args.check: path.write_text(new,encoding='utf-8')
    print('[OK] Tracking integration '+('compatible; no changes made' if args.check else 'installed; review git diff'))
if __name__=='__main__': main()
