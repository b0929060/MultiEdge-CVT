"""Apply only guarded Stage 4.3 hooks; no modifications to inference or matching."""
import argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def transform(s):
    def replace(a,b):
        nonlocal s
        if s.count(a)!=1: raise ValueError('Unexpected tracking anchor: '+repr(a[:100]))
        s=s.replace(a,b,1)
    if '--web-preview' in s: raise ValueError('Tracking preview already installed')
    if 'Stage 4.1.1: adaptive preflight before output' not in s: raise ValueError('Install startup fix first')
    replace('args = parser.parse_args()', '''parser.add_argument("--web-preview", action="store_true", help="Publish latest tracked camera frames for Dashboard (extra overhead)")
args = parser.parse_args()
if args.web_preview and not args.adaptive:
    parser.error("--web-preview requires --adaptive")''')
    replace('    perf_writer.writerow([\n        camera,', '''    if integration is not None and args.web_preview:
        has_ids = boxes is not None and boxes.id is not None
        integration.preview_frame(camera, index + 1, float(global_time), frame,
                                  ids if has_ids else (), bboxes if has_ids else ())

    perf_writer.writerow([
        camera,''')
    compile(s,'track_multicam_online.py','exec')
    return s

def main():
    p=argparse.ArgumentParser(); p.add_argument('--check',action='store_true'); a=p.parse_args()
    path=ROOT/'scripts/track_multicam_online.py'
    try: new=transform(path.read_text(encoding='utf-8'))
    except ValueError as exc: raise SystemExit(str(exc)) from None
    if not a.check: path.write_text(new,encoding='utf-8')
    print('[OK] Tracking preview '+('compatible; no changes made' if a.check else 'installed; review git diff'))
if __name__=='__main__': main()
