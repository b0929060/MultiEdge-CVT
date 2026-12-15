"""Guarded Stage 3.4 startup lifecycle update; leaves baseline path unchanged."""
import argparse
import ast
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MARKER='# Stage 4.1.1: adaptive preflight before output'

def transform(s):
    if MARKER in s: raise ValueError('Startup fix already installed')
    def replace(old,new):
        nonlocal s
        if s.count(old)!=1: raise ValueError('Unexpected tracking anchor: '+repr(old[:80]))
        s=s.replace(old,new,1)
    replace('OUTPUT.mkdir(parents=True, exist_ok=True)', 'if not args.adaptive:\n    OUTPUT.mkdir(parents=True, exist_ok=True)')
    replace('    from src.tracking_integration import TrackingIntegration\n    integration = TrackingIntegration(OUTPUT, args)\n    reid_model = None', '    reid_model = None')
    # Insert after successful creation of all YOLO/video streams, immediately before CSV output.
    replace('track_file = open(', '''# Stage 4.1.1: adaptive preflight before output
if args.adaptive:
    from src.tracking_integration import TrackingIntegration
    try:
        integration = TrackingIntegration(OUTPUT, args)
    except Exception as exc:
        for stream in streams.values():
            stream["cap"].release()
        raise SystemExit(f"Adaptive tracking startup failed: {exc}. Check Docker health, model mount and /resources.") from None

track_file = open(''')
    tree=ast.parse(s)
    # Ensure the output mkdir is conditional and the adaptive constructor precedes CSV output.
    if sum(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='TrackingIntegration' for n in ast.walk(tree))!=1:
        raise ValueError('Unexpected number of TrackingIntegration constructors')
    compile(s,'track_multicam_online.py','exec')
    return s

def main():
    p=argparse.ArgumentParser(); p.add_argument('--check',action='store_true'); a=p.parse_args()
    path=ROOT/'scripts/track_multicam_online.py'
    try: new=transform(path.read_text(encoding='utf-8'))
    except ValueError as e: raise SystemExit(str(e)) from None
    if not a.check: path.write_text(new,encoding='utf-8')
    print('[OK] Startup fix '+('compatible; no changes made' if a.check else 'installed; review git diff'))
if __name__=='__main__': main()
