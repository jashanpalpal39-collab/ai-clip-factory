import bisect
import json
import math
import os
import subprocess
import sys
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from auto_edit import CLIPS, load_words, build_caption_lines, caption_at, draw_caption, detect_face_centers, interp_keyframes, zoom_at, crop_rect, FONT_PATH

HOOKS = {
    "clip1_mother_get_married": "MY MOTHER\nSAID GET MARRIED",
    "clip2_once_a_cheater": "ONCE A CHEATER\nALWAYS A CHEATER?",
    "clip3_grindr_phone": "I PUT GRINDR\nON HIS PHONE",
    "clip4_bisexual_attention": "BISEXUAL FOR\nNO ATTENTION?",
    "clip5_parent_teacher": "PARENT-TEACHER\nSAID SHE LOVES YOU",
    "clip6_love_poem": "THE POEM THAT\nSTOPPED THE ROOM",
}

PLANS = {
    "clip1_mother_get_married": [(0.0, 5.8, "blur"), (5.8, 999.0, "crop")],
    "clip2_once_a_cheater": [(0.0, 3.6, "blur"), (3.6, 20.0, "blur"), (20.0, 999.0, "crop")],
    "clip3_grindr_phone": [(0.0, 3.6, "blur"), (3.6, 999.0, "crop")],
    "clip4_bisexual_attention": [(0.0, 3.8, "blur"), (3.8, 999.0, "crop")],
    "clip5_parent_teacher": [(0.0, 4.0, "blur"), (4.0, 15.0, "blur"), (15.0, 999.0, "crop")],
    "clip6_love_poem": [(0.0, 999.0, "crop")],
}


def cover_resize(frame, out_w=1080, out_h=1920):
    h, w = frame.shape[:2]
    scale = max(out_w / w, out_h / h)
    nw, nh = int(math.ceil(w * scale)), int(math.ceil(h * scale))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
    x = (nw - out_w) // 2
    y = (nh - out_h) // 2
    return resized[y:y + out_h, x:x + out_w]


def render_crop(frame, cx, cy, zoom):
    h, w = frame.shape[:2]
    x, y, cw, ch = crop_rect(cx, cy, zoom, w, h)
    cropped = frame[y:y + ch, x:x + cw]
    if cropped.size == 0:
        cropped = frame
    return cv2.resize(cropped, (1080, 1920), interpolation=cv2.INTER_AREA if zoom > 1.03 else cv2.INTER_LINEAR)


def render_blur(frame, cx, cy, zoom):
    bg = cover_resize(frame)
    bg = cv2.GaussianBlur(bg, (0, 0), 28)
    bg = cv2.convertScaleAbs(bg, alpha=0.72)
    fg = render_crop(frame, cx, cy, max(1.0, zoom * 0.92))
    fg = cv2.resize(fg, (940, 1671), interpolation=cv2.INTER_AREA)
    x = (1080 - 940) // 2
    y = (1920 - 1671) // 2
    out = bg.copy()
    out[y:y + 1671, x:x + 940] = fg
    # subtle border to make the inset feel intentional
    cv2.rectangle(out, (x - 3, y - 3), (x + 940 + 3, y + 1671 + 3), (255, 255, 255), 3)
    return out


def layout_at(plan, t):
    for start, end, mode in plan:
        if start <= t < end:
            return mode
    return plan[-1][2]


def draw_hook(frame_bgr, text, t):
    if t > 3.4:
        return frame_bgr
    img = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(img)
    lines = text.split("\n")
    font_size = 74
    font = ImageFont.truetype(FONT_PATH, font_size)
    while max(draw.textlength(line, font=font) for line in lines) > 760 and font_size > 42:
        font_size -= 3
        font = ImageFont.truetype(FONT_PATH, font_size)
    line_h = int(font_size * 1.12)
    box_w = int(max(draw.textlength(line, font=font) for line in lines) + 90)
    box_h = line_h * len(lines) + 54
    x0 = (1080 - box_w) // 2
    y0 = 330
    # fade/scale in
    a = min(1.0, t / 0.45)
    if a < 1.0:
        # cheap fade by blending with previous frame is skipped; just draw
        pass
    draw.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=28, fill=(255, 176, 32))
    draw.rectangle([x0, y0, x0 + box_w, y0 + 14], fill=(255, 120, 20))
    yy = y0 + 27
    for line in lines:
        draw.text(((1080 - draw.textlength(line, font=font)) / 2, yy), line, font=font, fill=(20, 16, 12), stroke_width=0)
        yy += line_h
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def edit_clip_v2(cfg, words):
    os.makedirs("clips_final_v2", exist_ok=True)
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
    out = "clips_final_v2/" + name + "_9x16.mp4"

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
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t = idx / fps
            cx, cy = interp_keyframes(keyframes, idx)
            z = zoom_at(t, duration, cfg["punch_times"], cfg["zoom_strength"])
            mode = layout_at(plan, t)
            if mode == "blur":
                out_frame = render_blur(frame, cx, cy, min(z, 1.12))
            else:
                out_frame = render_crop(frame, cx, cy, z)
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
    print(json.dumps({"name": name, "frames": idx, "duration": round(duration, 2), "mode_plan": plan, "out": out}, ensure_ascii=False))


def main():
    words = load_words()
    only = sys.argv[1] if len(sys.argv) > 1 else None
    for cfg in CLIPS:
        if only and cfg["name"] != only:
            continue
        edit_clip_v2(cfg, words)


if __name__ == "__main__":
    main()
