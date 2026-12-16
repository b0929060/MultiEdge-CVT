
from pathlib import Path
import argparse
import time
import csv

import cv2
import numpy as np
import torch
from ultralytics import YOLO
import sys


# ==================================================
# 1. Configuration
# ==================================================

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.reid import VehicleReID
from src.feature_cache import FeatureCache

DATASET = ROOT / "datasets" / "CityFlowV2"
MODEL_PATH = ROOT / "models" / "yolo11n.pt"

SPLIT = "validation"
SCENARIO = "S02"

CAMERAS = ["c007", "c006", "c009"]

parser = argparse.ArgumentParser()

parser.add_argument("--start", type=float, default=145)
parser.add_argument("--end", type=float, default=195)

parser.add_argument("--offset6", type=float, default=0.0)
parser.add_argument("--offset7", type=float, default=0.0)
parser.add_argument("--offset9", type=float, default=0.0)

parser.add_argument("--imgsz", type=int, default=640)
parser.add_argument("--conf", type=float, default=0.25)

parser.add_argument(
    "--layout",
    choices=["grid", "vertical", "horizontal"],
    default="grid"
)

parser.add_argument(
    "--benchmark",
    action="store_true"
)
parser.add_argument(
    "--display-fps",
    type=float,
    default=5.0
)
parser.add_argument(
    "--reid-interval",
    type=int,
    default=10
)

parser.add_argument(
    "--reid-history",
    type=int,
    default=5
)
parser.add_argument("--adaptive", action="store_true")
parser.add_argument("--adaptive-target", choices=["both", "c006", "c009"], default="both")
parser.add_argument("--adaptive-bandwidth-mbps", type=float, default=None)
parser.add_argument("--adaptive-ttl", type=float, default=15.0)
parser.add_argument("--adaptive-threshold", type=float, default=0.4)
parser.add_argument("--web-preview", action="store_true", help="Publish latest tracked camera frames for Dashboard (extra overhead)")
parser.add_argument("--camera-selection", choices=["broadcast", "shadow", "active"], default="broadcast")
parser.add_argument("--camera-model", type=Path, default=ROOT / "results/spatiotemporal/S02_train_000_130_official/camera_model.json")
parser.add_argument("--handoff-schedule", choices=["fixed", "shadow", "predictive"], default="fixed")
parser.add_argument("--predictive-policy", choices=["v1", "v2"], default="v1")
args = parser.parse_args()
if args.predictive_policy == "v2" and args.handoff_schedule == "fixed":
    parser.error("--predictive-policy v2 requires shadow or predictive schedule")
if args.handoff_schedule != "fixed" and not args.adaptive:
    parser.error("--handoff-schedule shadow/predictive requires --adaptive")
if args.camera_selection != "broadcast" and not args.adaptive:
    parser.error("--camera-selection shadow/active requires --adaptive")
if args.web_preview and not args.adaptive:
    parser.error("--web-preview requires --adaptive")
if args.adaptive:
    import math
    if args.adaptive_bandwidth_mbps is not None and (not math.isfinite(args.adaptive_bandwidth_mbps) or args.adaptive_bandwidth_mbps <= 0):
        parser.error("adaptive bandwidth must be positive")
    if not (0 < args.adaptive_ttl <= 3600 and -1 <= args.adaptive_threshold <= 1):
        parser.error("invalid adaptive TTL or threshold")
if args.display_fps <= 0:
    raise ValueError("display-fps must be positive")
if args.reid_interval <= 0:
    raise ValueError("Invalid Re-ID interval")

if args.reid_history <= 0:
    raise ValueError("Invalid feature history size")

DISPLAY_INTERVAL = 1.0 / args.display_fps

if args.end <= args.start:
    raise ValueError("end must be greater than start")

manual_offsets = {
    "c006": args.offset6,
    "c007": args.offset7,
    "c009": args.offset9
}

run_name = time.strftime("%Y%m%d_%H%M%S")

OUTPUT = (
    ROOT / "results" /
    ("adaptive_tracking" if args.adaptive else "multicam_tracking") / run_name
)

if not args.adaptive:
    OUTPUT.mkdir(parents=True, exist_ok=True)

DISPLAY_W = 640
DISPLAY_H = 360

WINDOW_NAME = "S02 - Multi Camera Tracking"

assert torch.cuda.is_available(), "CUDA unavailable"

print("GPU:", torch.cuda.get_device_name(0))


# ==================================================
# 2. Load official timestamps
# ==================================================

offsets = {}
feature_events = []

timestamp_path = (
    DATASET / "cam_timestamp" / f"{SCENARIO}.txt"
)

for line in timestamp_path.read_text().splitlines():

    if line.strip():

        camera, offset = line.split()
        offsets[camera] = float(offset)


# ==================================================
# 3. Display functions
# ==================================================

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

    if layout == "horizontal":
        return np.hstack(panels)

    bottom = np.hstack([
        panels[1],
        panels[2]
    ])

    top = np.zeros_like(bottom)

    h, w = panels[0].shape[:2]
    x = (top.shape[1] - w) // 2

    top[:h, x:x+w] = panels[0]

    return np.vstack([top, bottom])


# ==================================================
# 4. Initialize independent camera trackers
# ==================================================

streams = {}
integration = None
if args.adaptive:
    reid_model = None
else:
    reid_model = VehicleReID(
        ROOT / "models" / "vehicle_reid.onnx"
    )

torch.cuda.reset_peak_memory_stats()

for camera in CAMERAS:

    video_path = (
        DATASET / SPLIT / SCENARIO /
        camera / "vdo.avi"
    )

    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        raise RuntimeError(f"Cannot open {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS)

    if fps <= 0:
        raise RuntimeError(f"Invalid FPS: {camera}")

    frame_count = int(
        cap.get(cv2.CAP_PROP_FRAME_COUNT)
    )

    effective_offset = (
        offsets[camera] - manual_offsets[camera]
    )

    local_start = max(
        0.0,
        args.start - effective_offset
    )

    start_index = int(
        np.floor(local_start * fps + 1e-8)
    )

    if start_index >= frame_count:
        raise ValueError(f"Start exceeds video: {camera}")

    cap.set(cv2.CAP_PROP_POS_FRAMES, start_index)

    streams[camera] = {
        "cap": cap,
        "model": YOLO(str(MODEL_PATH)),
        "fps": fps,
        "count": frame_count,
        "offset": effective_offset,
        "next_index": start_index,
        "last_index": -1,
        "panel": np.zeros(
            (DISPLAY_H, DISPLAY_W, 3),
            dtype=np.uint8
        ),
        "processed": 0,
        "times": [],
        "finished": False,
        "last_render_time": float("-inf"),
        "feature_cache": FeatureCache(interval=args.reid_interval,history_size=args.reid_history),
        "reid_count": 0,
        "reid_times": []
    }

    print(
        f"{camera}: FPS={fps}, "
        f"official offset={offsets[camera]:.3f}, "
        f"manual correction={manual_offsets[camera]:+.3f}, "
        f"effective offset={effective_offset:.3f}"
    )


# ==================================================
# 5. CSV output
# ==================================================

# Stage 4.1.1: adaptive preflight before output
if args.adaptive:
    from src.tracking_integration import TrackingIntegration
    try:
        import hashlib
        args.camera_context = dict(
            scenario=SCENARIO, start_s=args.start, end_s=args.end,
            manual_offsets_s=manual_offsets.copy(), official_offsets_s={c: offsets[c] for c in CAMERAS},
            timestamp_sha256=hashlib.sha256(timestamp_path.read_bytes()).hexdigest(),
            cameras={c: dict(fps=v["fps"], offset=v["offset"], frames=v["count"],
                            width=int(v["cap"].get(cv2.CAP_PROP_FRAME_WIDTH)),
                            height=int(v["cap"].get(cv2.CAP_PROP_FRAME_HEIGHT))) for c,v in streams.items()})
        integration = TrackingIntegration(OUTPUT, args)
    except Exception as exc:
        for stream in streams.values():
            stream["cap"].release()
        raise SystemExit(f"Adaptive tracking startup failed: {exc}. Check Docker health, model mount and /resources.") from None

track_file = open(
    OUTPUT / "tracking_results.csv",
    "w",
    newline="",
    encoding="utf-8"
)

track_writer = csv.writer(track_file)

track_writer.writerow([
    "camera",
    "frame_id",
    "global_time",
    "local_id",
    "class_id",
    "confidence",
    "x1", "y1", "x2", "y2",
    "center_x", "center_y",
    "bottom_x", "bottom_y"
])

perf_file = open(
    OUTPUT / "performance.csv",
    "w",
    newline="",
    encoding="utf-8"
)

perf_writer = csv.writer(perf_file)

perf_writer.writerow([
    "camera",
    "frame_id",
    "global_time",
    "tracking_ms",
    "decode_ms",
    "tracked_objects",
    "gpu_allocated_mb",
    "gpu_reserved_mb"
])


# ==================================================
# 6. Process one frame
# ==================================================

def process_frame(camera, stream):

    index = stream["next_index"]

    if index >= stream["count"]:
        stream["finished"] = True
        return False

    global_time = (
        stream["offset"] + index / stream["fps"]
    )

    if global_time >= args.end:
        stream["finished"] = True
        return False

    decode_start = time.perf_counter()

    ret, frame = stream["cap"].read()

    decode_ms = (
        time.perf_counter() - decode_start
    ) * 1000

    if not ret:
        stream["finished"] = True
        return False

    stream["next_index"] += 1
    stream["last_index"] = index

    # Independent YOLO and ByteTrack instance
    start = time.perf_counter()

    result = stream["model"].track(
        frame,
        persist=True,
        tracker="bytetrack.yaml",
        device=0,
        imgsz=args.imgsz,
        conf=args.conf,
        classes=[2, 3, 5, 7],
        verbose=False
    )[0]

    torch.cuda.synchronize()

    elapsed = (
        time.perf_counter() - start
    )

    stream["processed"] += 1
    stream["times"].append(elapsed)

    if integration is not None and camera == "c007" and integration.predictive is not None:
        integration.predictive.expire(float(global_time))
    boxes = result.boxes
    tracked_objects = 0

    if boxes is not None and boxes.id is not None:

        ids = boxes.id.int().cpu().numpy()
        bboxes = boxes.xyxy.cpu().numpy()
        classes = boxes.cls.int().cpu().numpy()
        scores = boxes.conf.cpu().numpy()

        tracked_objects = len(ids)

        for local_id, bbox, cls, conf in zip(
            ids, bboxes, classes, scores
        ):

            x1, y1, x2, y2 = map(float, bbox)
            local_id = int(local_id)

            if integration is not None and camera == "c007" and args.camera_selection != "broadcast":
                integration.observe_source(local_id, index + 1, bbox, frame.shape[1], frame.shape[0])
            source_gate = None
            if integration is not None and camera == "c007" and integration.predictive is not None:
                H, W = frame.shape[:2]
                # Same integer clipping and minimum dimensions as the actual crop gate.
                try:
                    l, t = max(0, int(x1)), max(0, int(y1))
                    r, b = min(W, int(x2)), min(H, int(y2))
                    # Match NumPy slicing even for out-of-frame boxes.
                    valid = len(range(*slice(l,r).indices(W))) >= 40 and len(range(*slice(t,b).indices(H))) >= 30
                except (ValueError, OverflowError):
                    valid = False
                observed_gate = integration.observe_predictive(local_id,index+1,float(global_time),bbox,W,H,valid)
                if args.handoff_schedule == "predictive":
                    source_gate = observed_gate
            cache = stream["feature_cache"]

            cache.observe(
                local_id,
                index + 1,
                bbox
            )

            if ((integration.due(local_id, index + 1) if source_gate is None else source_gate)
                if integration is not None and camera == "c007"
                else cache.should_extract(local_id, index + 1)) :

                H, W = frame.shape[:2]

                left = max(0, int(x1))
                top = max(0, int(y1))

                right = min(W, int(x2))
                bottom = min(H, int(y2))

                crop = frame[
                    top:bottom,
                    left:right
                ]

                if (
                    crop.size > 0
                    and crop.shape[1] >= 40
                    and crop.shape[0] >= 30
                ):

                    if integration is not None and camera == "c007":
                        source_times = integration.source(local_id, index + 1, float(global_time), crop)
                        stream["reid_count"] += len(source_times)
                        stream["reid_times"].extend(source_times)
                    else:
                        reid_start = time.perf_counter()

                        feature = (integration.extract(camera, crop)
                                   if integration is not None else reid_model.extract(crop))

                        reid_elapsed = (
                            time.perf_counter()
                            - reid_start
                        )

                        cache.update(
                            local_id,
                            index + 1,
                            feature
                        )
                        feature_events.append({
                            "camera": camera,
                            "local_id": int(local_id),
                            "frame_id": index + 1,
                            "global_time": float(global_time),
                            "bbox": np.asarray(
                                [x1, y1, x2, y2],
                                dtype=np.float32
                            ),
                            "embedding": cache.get_embedding(
                                local_id
                            ).copy()
                        })

                        stream["reid_count"] += 1

                        stream["reid_times"].append(
                            reid_elapsed
                        )
                        if integration is not None:
                            integration.match(camera, local_id, index + 1, float(global_time), cache.get_embedding(local_id))

            cx = (x1 + x2) / 2
            cy = (y1 + y2) / 2

            bx = cx
            by = y2

            track_writer.writerow([
                camera,
                index + 1,
                round(global_time, 3),
                int(local_id),
                int(cls),
                float(conf),
                x1, y1, x2, y2,
                cx, cy,
                bx, by
            ])

    if integration is not None and args.web_preview:
        has_ids = boxes is not None and boxes.id is not None
        integration.preview_frame(camera, index + 1, float(global_time), frame,
                                  ids if has_ids else (), bboxes if has_ids else ())

    perf_writer.writerow([
        camera,
        index + 1,
        round(global_time, 3),
        elapsed * 1000,
        decode_ms,
        tracked_objects,
        torch.cuda.memory_allocated() / 1024**2,
        torch.cuda.memory_reserved() / 1024**2
    ])

    if (
        not args.benchmark
        and global_time - stream["last_render_time"]
        >= DISPLAY_INTERVAL - 1e-8
    ):

        stream["last_render_time"] = global_time

        annotated = result.plot()

        image_panel = resize_with_padding(
            annotated,
            DISPLAY_W,
            DISPLAY_H - 55
        )

        header = np.zeros((55, DISPLAY_W, 3),dtype=np.uint8)

        panel = np.vstack([header,image_panel])

        cv2.rectangle(
            panel,
            (0, 0),
            (DISPLAY_W, 55),
            (20, 20, 20),
            -1
        )

        cv2.putText(
            panel,
            f"{camera} | Global: {global_time:.2f}s",
            (10, 22),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (255, 255, 255),
            2
        )

        cv2.putText(
            panel,
            f"Track: {elapsed*1000:.1f} ms"
            f" | IDs: {tracked_objects}",
            (10, 45),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 255, 0),
            1
        )

        stream["panel"] = panel

    return True


# ==================================================
# 7. Main synchronized tracking loop
# ==================================================

layout = args.layout

if not args.benchmark:

    cv2.namedWindow(
        WINDOW_NAME,
        cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO
    )

    cv2.resizeWindow(WINDOW_NAME, 1280, 720)

# Process initial frames before starting playback clock
for camera, stream in streams.items():
    process_frame(camera, stream)

wall_start = time.perf_counter()

paused = False
pause_start = 0.0
paused_duration = 0.0

lag_history = []
last_display_time = float("-inf")

try:

    while True:

        active = [
            (camera, stream)
            for camera, stream in streams.items()
            if not stream["finished"]
        ]

        if not active:
            break

        if not paused:

            # Process the next chronological frame.
            # Never skip frames to catch up.
            camera, stream = min(
                active,
                key=lambda item: (
                    item[1]["offset"]
                    + item[1]["next_index"]
                    / item[1]["fps"]
                )
            )

            next_time = (
                stream["offset"]
                + stream["next_index"]
                / stream["fps"]
            )

            if args.benchmark:

                process_frame(camera, stream)

            else:

                playback_time = (
                    args.start
                    + time.perf_counter()
                    - wall_start
                    - paused_duration
                )

                if next_time <= playback_time:

                    process_frame(camera, stream)

                    lag = max(
                        0.0,
                        args.start
                        + time.perf_counter()
                        - wall_start
                        - paused_duration
                        - next_time
                    )

                    lag_history.append(lag)

        if args.benchmark:
            continue
        
        if args.benchmark:
            continue

        now = time.perf_counter()

        if now - last_display_time < DISPLAY_INTERVAL:

            if paused:
                time.sleep(0.002)

            continue

        last_display_time = now

        panels = [
            streams[c]["panel"]
            for c in CAMERAS
        ]

        canvas = stack_panels(panels, layout)

        current_lag = (
            lag_history[-1] if lag_history else 0.0
        )

        cv2.putText(
            canvas,
            f"Latest frame lag: {current_lag*1000:.0f} ms",
            (10, 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (0, 255, 255),
            2
        )

        cv2.imshow(WINDOW_NAME, canvas)

        key = cv2.waitKey(1) & 0xFF

        if key == ord("q"):
            break

        elif key == ord(" "):

            if not paused:
                paused = True
                pause_start = time.perf_counter()

            else:
                paused_duration += (
                    time.perf_counter() - pause_start
                )

                paused = False

        elif key == ord("1"):
            layout = "grid"
            cv2.resizeWindow(WINDOW_NAME, 1280, 720)

        elif key == ord("2"):
            layout = "vertical"
            cv2.resizeWindow(WINDOW_NAME, 480, 810)

        elif key == ord("3"):
            layout = "horizontal"
            cv2.resizeWindow(WINDOW_NAME, 1440, 270)

        elif key == ord("s"):

            save_path = (
                OUTPUT /
                f"snapshot_{time.time_ns()}.jpg"
            )

            cv2.imwrite(str(save_path), canvas)

            print("Saved:", save_path)

finally:

    if paused:
        paused_duration += (
            time.perf_counter() - pause_start
        )

    wall_elapsed = max(
        1e-6,
        time.perf_counter()
        - wall_start
        - paused_duration
    )

    for stream in streams.values():
        stream["cap"].release()

    track_file.close()
    perf_file.close()

    cv2.destroyAllWindows()

if integration is not None:
    try:
        integration.finish()
    finally:
        integration.close()


# ==================================================
# 8. Benchmark summary
# ==================================================

print("\n========== MULTICAM SUMMARY ==========")

total_frames = 0

for camera, stream in streams.items():

    total_frames += stream["processed"]

    # Exclude warm-up frames
    times = stream["times"][20:]

    if not times:
        times = stream["times"]

    if not times:
        continue

    mean_time = np.mean(times)
    p95_time = np.percentile(times, 95)

    print(
        f"{camera}: "
        f"frames={stream['processed']}, "
        f"mean={mean_time*1000:.2f} ms, "
        f"P95={p95_time*1000:.2f} ms"
    )

measured_frames = max(0, total_frames - len(CAMERAS))

print("\nTotal processed frames:", total_frames)
print(f"Wall time (excluding startup): {wall_elapsed:.2f}s")

print(
    f"Aggregate processing FPS: "
    f"{measured_frames / wall_elapsed:.2f}"
)

if lag_history:

    print(
        f"Mean frame lag: "
        f"{np.mean(lag_history)*1000:.2f} ms"
    )

    print(
        f"P95 frame lag: "
        f"{np.percentile(lag_history,95)*1000:.2f} ms"
    )

    print(
        f"Max frame lag: "
        f"{max(lag_history)*1000:.2f} ms"
    )

print(
    f"Peak allocated VRAM: "
    f"{torch.cuda.max_memory_allocated()/1024**2:.2f} MB"
)

print(
    f"Peak reserved VRAM: "
    f"{torch.cuda.max_memory_reserved()/1024**2:.2f} MB"
)

print("\nResults saved to:", OUTPUT)
print("\n===== Re-ID Summary =====")

total_reid = 0

for camera, stream in streams.items():

    count = stream["reid_count"]

    total_reid += count

    times = np.array(
        stream["reid_times"]
    ) * 1000

    print(f"\n{camera}")

    print(
        "Re-ID extractions:",
        count
    )

    print(
        "Cached Local IDs:",
        len(
            stream["feature_cache"]
            .features
        )
    )

    if len(times) > 0:

        print(
            f"Mean Re-ID: "
            f"{times.mean():.2f} ms"
        )

        print(
            f"P95 Re-ID: "
            f"{np.percentile(times, 95):.2f} ms"
        )

print("\nTotal Re-ID extractions:", total_reid)

print(
    f"Re-ID extraction rate: "
    f"{total_reid / wall_elapsed:.2f} / sec"
)

feature_dir = OUTPUT / "features"

feature_dir.mkdir(
    parents=True,
    exist_ok=True
)

for camera, stream in streams.items():

    cache = stream["feature_cache"]

    ids = []
    features = []
    last_frames = []
    last_seen = []
    last_bboxes = []

    for local_id in cache.features:

        embedding = cache.get_embedding(
            local_id
        )

        if embedding is None:
            continue

        ids.append(local_id)

        features.append(embedding)

        last_frames.append(
            cache.last_frame[local_id]
        )

        last_seen.append(
            cache.last_seen[local_id]
        )

        last_bboxes.append(
            cache.last_bbox[local_id]
        )

    if features:

        np.savez_compressed(
            feature_dir / f"{camera}.npz",

            local_ids=np.array(ids),

            embeddings=np.stack(features),

            last_feature_frames=np.array(
                last_frames
            ),

            last_seen_frames=np.array(
                last_seen
            ),

            last_bboxes=np.array(
                last_bboxes
            )
        )

print("Features saved to:", feature_dir)
if feature_events:

    np.savez_compressed(
        OUTPUT / "feature_events.npz",

        cameras=np.array([
            e["camera"]
            for e in feature_events
        ]),

        local_ids=np.array([
            e["local_id"]
            for e in feature_events
        ]),

        frame_ids=np.array([
            e["frame_id"]
            for e in feature_events
        ]),

        global_times=np.array([
            e["global_time"]
            for e in feature_events
        ]),

        bboxes=np.stack([
            e["bbox"]
            for e in feature_events
        ]),

        embeddings=np.stack([
            e["embedding"]
            for e in feature_events
        ])
    )