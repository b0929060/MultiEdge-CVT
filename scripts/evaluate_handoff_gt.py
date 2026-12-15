"""Evaluate a completed adaptive run without running Docker or modifying the source files."""
import argparse
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.handoff_evaluation import evaluate

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-dir',required=True,type=Path)
    p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02')
    p.add_argument('--iou',type=float,default=.5)
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    out=a.output or a.run_dir/'handoff_evaluation'
    try: r=evaluate(a.run_dir,a.gt_root,out,iou=a.iou)
    except (OSError,ValueError,KeyError,TypeError) as e: p.exit(1,f'Evaluation failed: {e}\n')
    print(json.dumps(r,indent=2,ensure_ascii=False));print('Saved to:',out)
if __name__=='__main__':main()
