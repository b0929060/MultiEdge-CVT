
from pathlib import Path
import argparse
import time

import cv2
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "CityFlowV2"

SPLIT = "validation"
SCENARIO = "S02"
CAMERAS = ["c007", "c006", "c009"]

parser = argparse.ArgumentParser()
parser.add_argument("--start", type=float, default=120)
parser.add_argument("--end", type=float, default=192)
parser.add_argument("--target", type=int, default=78)

parser.add_argument(
    "--layout",
    choices=["grid", "vertical", "horizontal"],
    default="grid"
)
parser.add_argument("--offset6", type=float, default=0.0)
parser.add_argument("--offset7", type=float, default=0.0)
parser.add_argument("--offset9", type=float, default=0.0)
args = parser.parse_args()
layout = args.layout

offsets = {}

timestamp_path = (
    DATASET / "cam_timestamp" / f"{SCENARIO}.txt"
)
manual_offsets = {
    "c006": args.offset6,
    "c007": args.offset7,
    "c009": args.offset9
}
for line in timestamp_path.read_text().splitlines():
    if line.strip():
        camera, offset = line.split()
        offsets[camera] = float(offset)

streams = {}

for camera in CAMERAS:

    camera_dir = (
        DATASET / SPLIT / SCENARIO / camera
    )

    cap = cv2.VideoCapture(
        str(camera_dir / "vdo.avi")
    )

    if not cap.isOpened():
        raise RuntimeError(f"Cannot open {camera}")

    gt = pd.read_csv(
        camera_dir / "gt" / "gt.txt",
        header=None
    )

    gt = gt[gt[1] == args.target]

    streams[camera] = {
        "cap": cap,
        "fps": cap.get(cv2.CAP_PROP_FPS),
        "count": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
        "offset": offsets[camera],
        "gt": {
            int(frame): rows.values
            for frame, rows in gt.groupby(0)
        },
        "last_index": -1,
        "frame": None
    }

DISPLAY_W = 640
DISPLAY_H = 360

def resize_with_padding(image, target_w, target_h):

    h, w = image.shape[:2]

    scale = min(target_w / w, target_h / h)

    new_w = max(1, int(w * scale))
    new_h = max(1, int(h * scale))

    resized = cv2.resize(
        image,
        (new_w, new_h),
        interpolation=cv2.INTER_AREA
    )

    canvas = np.zeros(
        (target_h, target_w, 3),
        dtype=np.uint8
    )

    x = (target_w - new_w) // 2
    y = (target_h - new_h) // 2

    canvas[y:y+new_h, x:x+new_w] = resized

    return canvas


def stack_panels(panels, layout):

    if layout == "vertical":
        return np.vstack(panels)

    elif layout == "horizontal":
        return np.hstack(panels)

    else:

        # Bottom: c006 + c009
        bottom = np.hstack([
            panels[1],
            panels[2]
        ])

        # Top: c007 centered
        top = np.zeros_like(bottom)

        h, w = panels[0].shape[:2]

        x = (top.shape[1] - w) // 2

        top[:h, x:x+w] = panels[0]

        return np.vstack([top, bottom])


WINDOW_NAME = "CityFlowV2 - Synchronized GT Preview"

cv2.namedWindow(
    WINDOW_NAME,
    cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO
)
if layout == "grid":
    cv2.resizeWindow(WINDOW_NAME, 1280, 720)
elif layout == "vertical":
    cv2.resizeWindow(WINDOW_NAME, 480, 810)
else:
    cv2.resizeWindow(WINDOW_NAME, 1440, 270)

start_clock = time.perf_counter()

try:
    while True:

        global_time = (
            args.start
            + time.perf_counter()
            - start_clock
        )

        if global_time >= args.end:
            break

        panels = []

        for camera, stream in streams.items():

            local_time = (global_time 
                          - stream["offset"] 
                          + manual_offsets.get(camera, 0.0))

            index = int(
                np.floor(local_time * stream["fps"])
            )

            cap = stream["cap"]

            if index < 0 or index >= stream["count"]:
                frame = np.zeros(
                    (DISPLAY_H, DISPLAY_W, 3),
                    dtype=np.uint8
                )
            else:

                if index != stream["last_index"]:

                    if index != stream["last_index"] + 1:
                        cap.set(
                            cv2.CAP_PROP_POS_FRAMES,
                            index
                        )

                    ret, image = cap.read()

                    stream["frame"] = (
                        image if ret else None
                    )

                    stream["last_index"] = index

                image = stream["frame"]

                if image is None:
                    frame = np.zeros(
                        (DISPLAY_H, DISPLAY_W, 3),
                        dtype=np.uint8
                    )
                else:
                    frame = image.copy()

                    # GT frame numbering starts at 1
                    rows = stream["gt"].get(
                        index + 1, []
                    )

                    for row in rows:
                        x, y, w, h = map(
                            int, row[2:6]
                        )

                        cv2.rectangle(
                            frame,
                            (x, y),
                            (x+w, y+h),
                            (0, 255, 0),
                            4
                        )

                        cv2.putText(
                            frame,
                            f"GT ID {args.target}",
                            (x, max(30, y-10)),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            1,
                            (0, 255, 0),
                            3
                        )

                    frame = resize_with_padding(
                        frame,
                        DISPLAY_W,
                        DISPLAY_H
                    )

            cv2.putText(
                frame,(f"{camera} | Global: {global_time:.2f}s "
                f"| Corr: {manual_offsets.get(camera, 0):+.2f}s"),(10, 25),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (255, 255, 255),
                2
            )

            panels.append(frame)

        canvas = stack_panels(panels, layout)

        cv2.imshow(WINDOW_NAME, canvas)

        key = cv2.waitKey(10) & 0xFF

        if key == ord("q"):
            break

        elif key == ord("1"):
            layout = "grid"
            cv2.resizeWindow(WINDOW_NAME, 1280, 720)

        elif key == ord("2"):
            layout = "vertical"
            cv2.resizeWindow(WINDOW_NAME, 480, 810)

        elif key == ord("3"):
            layout = "horizontal"
            cv2.resizeWindow(WINDOW_NAME, 1440, 270)
        elif key == ord("a"):
            manual_offsets["c007"] -= 0.5
            print(f"c007 correction: "f"{manual_offsets['c007']:.2f}s")

        elif key == ord("d"):
            manual_offsets["c007"] += 0.5
            print(f"c007 correction: "f"{manual_offsets['c007']:.2f}s")
            
        elif key == ord("r"):
            manual_offsets["c007"] = 0.0

finally:
    for stream in streams.values():
        stream["cap"].release()

    cv2.destroyAllWindows()
