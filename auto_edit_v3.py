import json
import math
import os
import subprocess
import sys
import cv2
import numpy as np
from auto_edit import CLIPS, load_words, build_caption_lines, caption_at, draw_caption, detect_face_centers, interp_keyframes, zoom_at
from auto_edit_v2 import HOOKS, PLANS, cover_resize, render_crop, render_blur, layout_at, draw_hook


def rotation_at(t, duration, strength):
    if strength <= 0:
        return 0.0
    intro = 2.6 * math.exp(-(((t - 0.85) / 0.55) ** 2))
    whip = -1.5 * math.exp(-(((t - 3.9) / 0.5) ** 2))
    settle = 0.7 * math.sin(min(t, duration) * 0.9) * math.exp(-t / 18.0)
    return (intro + whip + settle) * strength


def apply_rotation(frame, angle):
    if abs(angle) < 0.05:
        return frame
    h, w = frame.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(frame, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def zoom_v3(t, duration, cfg):
    z = zoom_at(t, duration, cfg["punch_times"], cfg["zoom_strength"])
    z += 0.075 * math.exp(-(((t - 1.15) / 1.0) ** 2))
    return min(1.32, max(1.0, z))


def render_v3(frame, cx, cy, z, mode):
    if mode == "blur":
        return render_blur(frame, cx, cy, min(z, 1.10))
    return render_crop(frame, cx, cy, z)


def edit_clip_v3(cfg, words):
    os.makedirs("clips_final_v3", exist_ok=True)
    name = cfg["name"]
    cap = cv2.VideoCapture(cfg["input"])
    if not cap.isOpened():
        raise RuntimeError("cannot open " + cfg["input"])
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = frame_count / fps if fps else 60.0
    keyframes = detect_face_centers(cap, fps, frame_count, width, height)
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    captions = build_caption_lines(words, cfg["source_start"], cfg["source_start"] + duration + 0.5)
    plan = PLANS.get(name, [(0.0, 3.5, "blur"), (3.5, 999.0, "crop")])
    hook = HOOKS.get(name, "")
    rot_strength = 0.45 if name == "clip6_love_poem" else 1.0
    out = "clips_final_v3/" + name + "_9x16.mp4"

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1080x1920", "-r", str(fps), "-i", "-",
        "-i", cfg["input"],
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
        out,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    idx = 0
    faces_used = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t = idx / fps
            cx, cy = interp_keyframes(keyframes, idx)
            if len(keyframes) > 2:
                faces_used += 1
            z = zoom_v3(t, duration, cfg)
            mode = layout_at(plan, t)
            out_frame = render_v3(frame, cx, cy, z, mode)
            out_frame = apply_rotation(out_frame, rotation_at(t, duration, rot_strength))
            text = caption_at(captions, t)
            if text:
                out_frame = draw_caption(out_frame, text, cfg["keywords"])
            if hook:
                out_frame = draw_hook(out_frame, hook, t)
            proc.stdin.write(out_frame.tobytes())
            idx += 1
        proc.stdin.close()
        proc.wait()
    except Exception:
        try:
            proc.stdin.close()
        except Exception:
            pass
        proc.kill()
        raise
    finally:
        cap.release()
    print(json.dumps({"name": name, "frames": idx, "duration": round(duration, 2), "faces_keyframes": len(keyframes), "out": out}, ensure_ascii=False))


def main():
    words = load_words()
    only = sys.argv[1] if len(sys.argv) > 1 else None
    for cfg in CLIPS:
        if only and cfg["name"] != only:
            continue
        edit_clip_v3(cfg, words)


if __name__ == "__main__":
    main()
