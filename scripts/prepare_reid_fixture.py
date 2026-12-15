"""Extract one real, GT-annotated vehicle crop for transport validation, not accuracy."""
import argparse
import csv
import json
from pathlib import Path
import cv2

ROOT = Path(__file__).resolve().parents[1]


def prepare(video, gt, output, near_seconds):
    cap = cv2.VideoCapture(str(video))
    try:
        if not cap.isOpened():
            raise RuntimeError(f'Cannot open {video}')
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if fps <= 0 or count <= 0:
            raise RuntimeError('Invalid video metadata')
        desired = min(count, max(1, round(near_seconds * fps) + 1))
        rows = []
        with Path(gt).open(newline='', encoding='utf-8-sig') as f:
            for row in csv.reader(f):
                if len(row) < 6:
                    continue
                frame, vid, x, y, w, h = (int(float(v)) for v in row[:6])
                if 1 <= frame <= count and w >= 40 and h >= 30:
                    rows.append((frame, vid, x, y, w, h))
        rows.sort(key=lambda r: (abs(r[0]-desired), -r[4]*r[5]))
        for frame, vid, x, y, w, h in rows[:200]:
            if not cap.set(cv2.CAP_PROP_POS_FRAMES, frame-1):
                continue
            ok, image = cap.read()
            if not ok:
                continue
            H, W = image.shape[:2]
            x1, y1, x2, y2 = max(0,x), max(0,y), min(W,x+w), min(H,y+h)
            if x2-x1 < 40 or y2-y1 < 30:
                continue
            output = Path(output)
            output.parent.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(str(output), image[y1:y2,x1:x2]):
                raise RuntimeError(f'Cannot write {output}')
            meta = dict(camera='c007', frame_1_based=frame, gt_vehicle_id=vid,
                        local_video_seconds=(frame-1)/fps, bbox=[x1,y1,x2,y2], video=str(video), gt=str(gt))
            output.with_suffix('.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
            return meta
        raise RuntimeError('No valid annotated crop found')
    finally:
        cap.release()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    camera = ROOT/'datasets/CityFlowV2/validation/S02/c007'
    p.add_argument('--video', type=Path, default=camera/'vdo.avi')
    p.add_argument('--gt', type=Path, default=camera/'gt/gt.txt')
    p.add_argument('--output', type=Path, default=ROOT/'results/reid_validation/c007_fixture.png')
    p.add_argument('--near-seconds', type=float, default=145)
    a = p.parse_args()
    print(json.dumps(prepare(a.video,a.gt,a.output,a.near_seconds), indent=2))
    print(f'[OK] saved {a.output}')

if __name__ == '__main__':
    main()
