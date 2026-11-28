import bisect
import json
import math
import os
import subprocess
import sys
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/system/fonts/Roboto-Bold.ttf",
    "/system/fonts/Roboto-Regular.ttf",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "font.ttf"),
]
FONT_PATH = next((p for p in FONT_CANDIDATES if os.path.exists(p)), FONT_CANDIDATES[0])

CLIPS = [
    {
        "name": "clip1_mother_get_married",
        "input": "clips_rough/clip1_mother_get_married.mp4",
        "out": "clips_final/clip1_mother_get_married_9x16.mp4",
        "source_start": 279.0,
        "keywords": {"mother", "married", "embarrassment", "get", "girl"},
        "punch_times": [21.0],
        "zoom_strength": 1.0,
    },
    {
        "name": "clip2_once_a_cheater",
        "input": "clips_rough/clip2_once_a_cheater.mp4",
        "out": "clips_final/clip2_once_a_cheater_9x16.mp4",
        "source_start": 527.0,
        "keywords": {"cheater", "girlfriend", "fries", "story", "married"},
        "punch_times": [15.0, 34.0],
        "zoom_strength": 1.0,
    },
    {
        "name": "clip3_grindr_phone",
        "input": "clips_rough/clip3_grindr_phone.mp4",
        "out": "clips_final/clip3_grindr_phone_9x16.mp4",
        "source_start": 1251.0,
        "keywords": {"grindr", "phone", "pictures", "dick", "pics", "profile"},
        "punch_times": [33.0],
        "zoom_strength": 1.05,
    },
    {
        "name": "clip4_bisexual_attention",
        "input": "clips_rough/clip4_bisexual_attention.mp4",
        "out": "clips_final/clip4_bisexual_attention_9x16.mp4",
        "source_start": 1509.0,
        "keywords": {"bisexual", "attention", "phone", "grinder", "hotel", "booking", "guy"},
        "punch_times": [45.0],
        "zoom_strength": 1.05,
    },
    {
        "name": "clip5_parent_teacher",
        "input": "clips_rough/clip5_parent_teacher.mp4",
        "out": "clips_final/clip5_parent_teacher_9x16.mp4",
        "source_start": 3359.0,
        "keywords": {"parent-teacher", "father", "girl", "grinder", "angry", "loves"},
        "punch_times": [31.0],
        "zoom_strength": 1.0,
    },
    {
        "name": "clip6_love_poem",
        "input": "clips_rough/clip6_love_poem.mp4",
        "out": "clips_final/clip6_love_poem_9x16.mp4",
        "source_start": 2606.73,
        "keywords": {"love", "life", "choose", "each", "other", "perfect"},
        "punch_times": [17.0, 31.0],
        "zoom_strength": 0.65,
    },
]


def load_words():
    words = []
    with open("merged_words.jsonl", "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                words.append(json.loads(line))
    return words


def build_caption_lines(words, start_abs, end_abs):
    inside = []
    for w in words:
        if w["end"] >= start_abs and w["start"] <= end_abs:
            text = w["word"].strip()
            if text:
                inside.append({"start": w["start"] - start_abs, "end": w["end"] - start_abs, "text": text})
    lines = []
    cur = []
    cur_start = None
    for w in inside:
        if cur_start is None:
            cur_start = w["start"]
        gap = w["start"] - (cur[-1]["end"] if cur else cur_start)
        if cur and (len(cur) >= 3 or gap > 0.9 or w["end"] - cur_start > 2.6 or any(p in w["text"] for p in ".!?")):
            lines.append(cur)
            cur = []
            cur_start = w["start"]
        cur.append(w)
    if cur:
        lines.append(cur)
    merged = []
    for line in lines:
        text = " ".join(x["text"] for x in line).strip()
        if text:
            merged.append({"start": line[0]["start"], "end": line[-1]["end"], "text": text})
    return merged


def caption_at(lines, t):
    starts = [l["start"] for l in lines]
    i = bisect.bisect_right(starts, t) - 1
    if i >= 0 and lines[i]["start"] <= t < lines[i]["end"] + 0.08:
        return lines[i]["text"]
    return None


def get_font(size):
    return ImageFont.truetype(FONT_PATH, size)


def draw_caption(frame_bgr, text, keywords):
    img = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(img)
    tokens = text.upper().split(" ")
    base_size = 58 if len(text) <= 34 else 50 if len(text) <= 48 else 44
    font = get_font(base_size)
    stroke = 5
    # shrink until it fits comfortably
    while font.getlength(text.upper()) > 920 and base_size > 30:
        base_size -= 2
        font = get_font(base_size)
        stroke = max(3, base_size // 12)
    widths = [draw.textlength(tok, font=font) for tok in tokens]
    space_w = draw.textlength(" ", font=font)
    total = sum(widths) + space_w * (len(tokens) - 1)
    x = (1080 - total) / 2
    y = 1010
    for tok, w in zip(tokens, widths):
        fill = (255, 204, 51) if tok.strip(".,!?…").lower() in keywords else (255, 255, 255)
        draw.text((x, y), tok, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))
        x += w + space_w
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def detect_face_centers(cap, fps, frame_count, width, height):
    model_path = "face_detection_yunet_2023mar.onnx"
    detector = None
    if os.path.exists(model_path):
        try:
            detector = cv2.FaceDetectorYN_create(model_path, "", (width, height), 0.6, 0.3, 5000)
        except Exception:
            detector = None
    if detector is None:
        return [(0, width / 2, height * 0.42), (frame_count - 1, width / 2, height * 0.42)]

    keyframes = []
    step = max(1, int(round(fps * float(os.environ.get("FACE_STEP", "0.4")))))
    for idx in range(0, frame_count, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            continue
        _, faces = detector.detect(frame)
        if faces is None or len(faces) == 0:
            continue
        # YuNet rows: x, y, w, h, landmarks..., score. Prefer confident, reasonably sized faces.
        candidates = [f for f in faces if float(f[2]) * float(f[3]) > 2500]
        pool = candidates if candidates else list(faces)
        best = max(pool, key=lambda f: float(f[14]) if len(f) > 14 else float(f[2]) * float(f[3]))
        cx = float(best[0]) + float(best[2]) / 2.0
        cy = float(best[1]) + float(best[3]) / 2.0
        keyframes.append((idx, cx, cy))
    if not keyframes:
        keyframes = [(0, width / 2, height * 0.42), (frame_count - 1, width / 2, height * 0.42)]
    return keyframes


def interp_keyframes(keyframes, frame_idx):
    if frame_idx <= keyframes[0][0]:
        return keyframes[0][1], keyframes[0][2]
    if frame_idx >= keyframes[-1][0]:
        return keyframes[-1][1], keyframes[-1][2]
    for i in range(len(keyframes) - 1):
        f0, x0, y0 = keyframes[i]
        f1, x1, y1 = keyframes[i + 1]
        if f0 <= frame_idx <= f1:
            a = 0 if f1 == f0 else (frame_idx - f0) / (f1 - f0)
            a = a * a * (3 - 2 * a)
            return x0 + (x1 - x0) * a, y0 + (y1 - y0) * a
    return keyframes[-1][1], keyframes[-1][2]


def zoom_at(t, duration, punch_times, strength):
    z = 1.0
    z += 0.085 * math.exp(-(((t - min(3.0, duration * 0.12)) / 1.4) ** 2))
    z += 0.105 * math.exp(-(((t - max(0.0, duration - 4.5)) / 2.2) ** 2))
    for pt in punch_times:
        z += 0.13 * strength * math.exp(-(((t - pt) / 1.8) ** 2))
    return min(1.28, max(1.0, z))


def crop_rect(cx, cy, zoom, src_w, src_h):
    # Base 9:16 crop at full height: 1080x608-ish. Zoom shrinks the crop around the face.
    base_h = float(src_h)
    base_w = base_h * 9.0 / 16.0
    h = base_h / zoom
    w = base_w / zoom
    h = min(h, float(src_h))
    w = min(w, h * 9.0 / 16.0)
    x = cx - w / 2.0
    y = cy - h / 2.0
    x = min(max(0.0, x), src_w - w)
    y = min(max(0.0, y), src_h - h)
    return int(round(x)), int(round(y)), int(round(w)), int(round(h))


def edit_clip(cfg, words):
    os.makedirs("clips_final", exist_ok=True)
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

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1080x1920", "-r", str(fps), "-i", "-",
        "-i", cfg["input"],
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
        cfg["out"],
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
            x, y, w, h = crop_rect(cx, cy, z, width, height)
            cropped = frame[y:y + h, x:x + w]
            if cropped.size == 0:
                cropped = frame
            resized = cv2.resize(cropped, (1080, 1920), interpolation=cv2.INTER_AREA if z > 1.03 else cv2.INTER_LINEAR)
            text = caption_at(captions, t)
            if text:
                resized = draw_caption(resized, text, cfg["keywords"])
            proc.stdin.write(resized.tobytes())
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
    print(json.dumps({"name": cfg["name"], "frames": idx, "duration": round(duration, 2), "captions": len(captions), "out": cfg["out"]}, ensure_ascii=False))


def main():
    words = load_words()
    only = sys.argv[1] if len(sys.argv) > 1 else None
    for cfg in CLIPS:
        if only and cfg["name"] != only:
            continue
        edit_clip(cfg, words)


if __name__ == "__main__":
    main()
