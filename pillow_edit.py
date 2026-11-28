"""PIL-based clip editor for phone (no OpenCV): face-follow crop, dynamic zoom, captions, hook."""
import base64
import json
import math
import os
import re
import subprocess
import urllib.request

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from ffmpeg_edit import load_clip_words, caption_lines_at

import sys
_frozen = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable) if _frozen else os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = getattr(sys, "_MEIPASS", BASE_DIR) if _frozen else os.path.dirname(os.path.abspath(__file__))
ROOT = ASSETS_DIR
FONTS_DIR = os.path.join(ASSETS_DIR, "fonts")
CAP_FONT = os.path.join(FONTS_DIR, "BebasNeue-Regular.ttf")
HOOK_FONT = os.path.join(FONTS_DIR, "Anton-Regular.ttf")


def probe(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate", "-of", "csv=p=0", video],
        capture_output=True, text=True).stdout.strip()
    parts = out.split(",")
    w, h = int(parts[0]), int(parts[1])
    num, den = parts[2].split("/") if len(parts) > 2 else ("30", "1")
    fps = float(num) / float(den) if float(den) else 30.0
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
        capture_output=True, text=True).stdout.strip() or 60)
    return w, h, fps, dur


def zoom_at(t, duration, punch_times, strength=1.0):
    z = 1.0
    z += 0.085 * math.exp(-(((t - min(3.0, duration * 0.12)) / 1.4) ** 2))
    z += 0.105 * math.exp(-(((t - max(0.0, duration - 4.5)) / 2.2) ** 2))
    for pt in punch_times:
        z += 0.13 * strength * math.exp(-(((t - pt) / 1.8) ** 2))
    return min(1.28, max(1.0, z))


def crop_rect(cx, cy, zoom, src_w, src_h):
    base_h = float(src_h)
    base_w = base_h * 9.0 / 16.0
    h = min(base_h / zoom, float(src_h))
    w = min(h * 9.0 / 16.0, float(src_w))
    if src_w / src_h < 9 / 16:
        w = min(float(src_w), h * 9.0 / 16.0)
    x = cx - w / 2.0
    y = cy - h / 2.0
    x = min(max(0.0, x), src_w - w)
    y = min(max(0.0, y), src_h - h)
    return int(round(x)), int(round(y)), int(round(w)), int(round(h))


def interp_kf(kfs, t):
    if not kfs:
        return None
    if t <= kfs[0][0]:
        return kfs[0][1], kfs[0][2]
    if t >= kfs[-1][0]:
        return kfs[-1][1], kfs[-1][2]
    for i in range(len(kfs) - 1):
        t0, x0, y0 = kfs[i]
        t1, x1, y1 = kfs[i + 1]
        if t0 <= t <= t1:
            a = 0 if t1 == t0 else (t - t0) / (t1 - t0)
            a = a * a * (3 - 2 * a)
            return x0 + (x1 - x0) * a, y0 + (y1 - y0) * a
    return kfs[-1][1], kfs[-1][2]


class CaptionRenderer:
    def __init__(self, keywords):
        self.kw = {k.strip(".,!?").lower() for k in keywords}
        try:
            self.font = ImageFont.truetype(CAP_FONT, 62)
        except Exception:
            self.font = ImageFont.truetype("/system/fonts/Roboto-Bold.ttf", 58)
        try:
            self.hfont = ImageFont.truetype(HOOK_FONT, 80)
            self.hfont2 = ImageFont.truetype(HOOK_FONT, 60)
        except Exception:
            self.hfont = self.font
            self.hfont2 = self.font

    def _styled(self, draw, text, font, cx, y, fill=(255, 255, 255), kw_fill=(255, 204, 51), active=None):
        tokens = text.split(" ")
        widths = [draw.textlength(tok, font=font) for tok in tokens]
        space_w = draw.textlength(" ", font=font)
        total = sum(widths) + space_w * (len(tokens) - 1)
        x = cx - total / 2
        for tok, w in zip(tokens, widths):
            clean = tok.strip(".,!?").lower()
            if active and clean == active:
                color = (64, 224, 255)
            elif clean in self.kw:
                color = kw_fill
            else:
                color = fill
            # outline
            for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3), (-3, -3), (3, 3), (-3, 3), (3, -3)):
                draw.text((x + dx, y + dy), tok, font=font, fill=(0, 0, 0))
            draw.text((x, y), tok, font=font, fill=color)
            x += w + space_w

    def caption(self, draw, text, img_w=1080, active=None):
        if text:
            self._styled(draw, text, self.font, img_w / 2, 1470, active=active)

    def hook(self, draw, hook_text, t, duration):
        if not hook_text or t > 3.4:
            return
        lines = hook_text.split("\n")
        # slide-in animation: lines rise into place over first 0.45s
        x = min(1.0, t / 0.45)
        ease = 1 - (1 - x) ** 3
        y = 300 - int(50 * (1 - ease))
        for i, ln in enumerate(lines):
            font = self.hfont if i == 0 else self.hfont2
            color = (255, 204, 51) if i == 0 else (255, 255, 255)
            self._styled(draw, ln, font, 540, y, fill=color, kw_fill=color)
            y += int(font.size * 1.05)


def gemini_face_track(video, duration, key, interval=2.0):
    """Ask Gemini Vision for face centers at intervals. Returns [(t, cx_norm, cy_norm), ...] or None."""
    tmp = os.path.join(os.path.dirname(video), "_faces")
    os.makedirs(tmp, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", video, "-vf", f"fps=1/{interval}",
                    os.path.join(tmp, "f%03d.jpg")], capture_output=True)
    frames = sorted(f for f in os.listdir(tmp) if f.endswith(".jpg"))
    if not frames:
        return None
    results = []
    BATCH = 8
    for bi in range(0, len(frames), BATCH):
        chunk = frames[bi:bi + BATCH]
        parts = [{"text": "For EACH image in order, find up to 2 largest human faces, largest first, and reply ONLY with JSON: "
                          '[{"i":0,"faces":[{"x":0.5,"y":0.4},{"x":0.3,"y":0.4}]}] where x,y are face centers as fractions 0-1 of image width/height. '
                          "One entry per image, same order. Empty faces list if none."}]
        for f in chunk:
            b64 = base64.b64encode(open(os.path.join(tmp, f), "rb").read()).decode()
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
        body = json.dumps({"contents": [{"parts": parts}],
                           "generationConfig": {"response_mime_type": "application/json", "temperature": 0.1}}).encode()
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent?key=" + key
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                    "User-Agent": "Mozilla/5.0"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode())
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            m = re.search(r"\[.*\]", text, re.S)
            arr = json.loads(m.group(0)) if m else []
        except Exception:
            arr = []
        for j, f in enumerate(chunk):
            idx = bi + j
            t = idx * interval
            entry = arr[j] if j < len(arr) else {}
            faces = entry.get("faces") if isinstance(entry, dict) else None
            pts = []
            if isinstance(faces, list):
                for fc in faces[:2]:
                    try:
                        pts.append((float(fc.get("x", 0.5)), float(fc.get("y", 0.45))))
                    except Exception:
                        pass
            if not pts:
                pts = [(0.5, 0.45)]
            results.append((t, pts))
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return results or None


def norm_kfs_to_pixels(face_results, src_w, src_h):
    """face_results: [(t, [(nx,ny),...])] -> [(t, [(cx,cy),...])] pixel coords."""
    return [(t, [(nx * src_w, ny * src_h) for nx, ny in pts]) for t, pts in face_results]


def interp_kf_pts(kfs, t):
    """Interpolate list of face points. kfs: [(t, [(x,y),...])]."""
    if not kfs:
        return None
    def _at(tt, idx):
        for k in kfs:
            if k[0] == tt:
                pts = k[1]
                return pts[idx] if idx < len(pts) else None
        return None
    if t <= kfs[0][0]:
        pts = kfs[0][1]
        return pts[:2] if pts else None
    if t >= kfs[-1][0]:
        pts = kfs[-1][1]
        return pts[:2] if pts else None
    for i in range(len(kfs) - 1):
        t0, p0 = kfs[i]
        t1, p1 = kfs[i + 1]
        if t0 <= t <= t1:
            a = 0 if t1 == t0 else (t - t0) / (t1 - t0)
            a = a * a * (3 - 2 * a)
            n = max(len(p0), len(p1))
            out = []
            for j in range(min(n, 2)):
                x0, y0 = p0[j] if j < len(p0) else p0[-1]
                x1, y1 = p1[j] if j < len(p1) else p1[-1]
                out.append((x0 + (x1 - x0) * a, y0 + (y1 - y0) * a))
            return out
    pts = kfs[-1][1]
    return pts[:2] if pts else None


def speech_keeps(words, dur, gap=0.75, pad=0.12):
    """Build keep-intervals covering speech; returns sorted [(s,e),...] or None."""
    spans = sorted((w["start"], w["end"]) for w in words if w["end"] > 0 and w["start"] < dur)
    if not spans:
        return None
    keeps, cs, ce = [], spans[0][0], spans[0][1]
    for s, e in spans[1:]:
        if s - ce <= gap:
            ce = max(ce, e)
        else:
            keeps.append((max(0.0, cs - pad), min(dur, ce + pad)))
            cs, ce = s, e
    keeps.append((max(0.0, cs - pad), min(dur, ce + pad)))
    if dur - sum(e - s for s, e in keeps) < 1.2 or len(keeps) > 40:
        return None
    return keeps


def make_time_map(keeps):
    """Return (map_t, out_dur). map_t converts source-time -> output-time."""
    starts = [k[0] for k in keeps]
    ends = [k[1] for k in keeps]
    new_s = []
    acc = 0.0
    for i, (s, e) in enumerate(keeps):
        new_s.append(s - acc)
        acc += (keeps[i + 1][0] - e) if i + 1 < len(keeps) else 0.0
    out_dur = sum(e - s for s, e in keeps)

    def map_t(t):
        if t <= keeps[0][0]:
            return max(0.0, t)
        for i in range(len(keeps)):
            if keeps[i][0] <= t <= keeps[i][1]:
                return new_s[i] + (t - keeps[i][0])
        # inside a removed gap -> clamp to end of previous keep
        j = max(i for i in range(len(keeps)) if keeps[i][1] <= t)
        return new_s[j] + (keeps[j][1] - keeps[j][0])
    return map_t, out_dur


def build_jumpcut_audio(src, keeps, out_wav):
    parts = []
    for i, (s, e) in enumerate(keeps):
        parts.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
    chain = "".join(f"[a{i}]" for i in range(len(keeps)))
    parts.append(f"{chain}concat=n={len(keeps)}:v=0:a=1[aout]")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src,
           "-filter_complex", ";".join(parts), "-map", "[aout]",
           "-ar", "44100", "-ac", "2", out_wav]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(out_wav)


def blur_bg_frame(img, src_w, src_h):
    scale = max(1080.0 / src_w, 1920.0 / src_h)
    bw, bh = int(src_w * scale) + 2, int(src_h * scale) + 2
    bg = img.resize((bw, bh), Image.BILINEAR)
    bg = bg.crop(((bw - 1080) // 2, (bh - 1920) // 2, (bw - 1080) // 2 + 1080, (bh - 1920) // 2 + 1920))
    bg = bg.resize((135, 240), Image.BILINEAR).filter(ImageFilter.GaussianBlur(20)).resize((1080, 1920), Image.BILINEAR)
    fw = 1080
    fh = int(src_h * fw / src_w)
    if fh > 1920:
        fh = 1920
        fw = int(src_w * fh / src_h)
    fg = img.resize((fw, fh), Image.BILINEAR)
    frame = bg.copy()
    frame.paste(fg, ((1080 - fw) // 2, (1920 - fh) // 2))
    return frame


def load_emoji_font(size=120):
    for p in ("/system/fonts/NotoColorEmoji.ttf", "/system/fonts/Emoji.ttf",
              "/system/fonts/NotoColorEmoji.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return None


def edit_clip_pil(cfg, words, out_path, face_kfs=None):
    """cfg: input/source_start/hook/keywords/punch_times/layout/emoji/style. face_kfs: [(t,cx,cy)] pixel coords."""
    src = cfg["input"]
    src_w, src_h, fps, dur = probe(src)
    ss = cfg.get("source_start", 0.0)
    rel_words = [{"start": w["start"] - ss, "end": w["end"] - ss, "word": w["word"]}
                 for w in words if w["end"] >= ss and w["start"] <= ss + dur + 0.5]
    cap_lines = load_clip_words(words, ss, ss + dur + 0.5)
    renderer = CaptionRenderer(cfg.get("keywords", set()))
    hook = cfg.get("hook", "")

    # Jump-cut planning: drop silences using word timings (times are clip-relative).
    keeps = speech_keeps(rel_words, dur) if cfg.get("jumpcut", True) else None
    audio_src = src
    tmp_wav = None
    map_t = None
    if keeps:
        tmp_wav = out_path + ".cut.wav"
        if build_jumpcut_audio(src, keeps, tmp_wav):
            audio_src = tmp_wav
            map_t, _ = make_time_map(keeps)
            cap_lines = [{"start": map_t(c["start"]), "end": map_t(c["end"]), "text": c["text"]}
                         for c in cap_lines]
            cap_lines = [c for c in cap_lines if c["end"] - c["start"] > 0.05]
        else:
            keeps = None
            try:
                os.remove(tmp_wav)
            except Exception:
                pass
            tmp_wav = None

    dec = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", src, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{src_w}x{src_h}", "-"],
        stdout=subprocess.PIPE)
    enc = subprocess.Popen([
        "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1080x1920", "-r", str(fps), "-i", "-",
        "-i", audio_src, "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", out_path],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    fsize = src_w * src_h * 3
    idx = 0
    import bisect
    word_times = sorted(
        [(w["start"], w["end"], re.sub(r"[^a-z0-9']", "", w["word"].lower()))
         for w in rel_words],
        key=lambda x: x[0])
    w_starts = [w[0] for w in word_times]
    if map_t:
        word_times = [(map_t(s), map_t(e), w) for s, e, w in word_times]
        word_times.sort(key=lambda x: x[0])
        w_starts = [w[0] for w in word_times]
    layout = cfg.get("layout") or "crop"
    emoji_font = load_emoji_font() if cfg.get("emoji") else None
    keep_ptr = 0

    # Optional B-roll picture-in-picture (stock footage overlay)
    broll_dec = None
    broll_img = None
    broll_size = None
    if cfg.get("broll_files") and layout != "split":
        bf = cfg["broll_files"][0]
        if os.path.exists(bf):
            try:
                bw, bh, bfps, bdur = probe(bf)
                dw = 340
                dh = max(2, int(bh * dw / bw))
                broll_dec = subprocess.Popen(
                    ["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", bf,
                     "-vf", f"scale={dw}:{dh}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{dw}x{dh}", "-"],
                    stdout=subprocess.PIPE)
                broll_size = (dw, dh, bfps, bdur)
            except Exception:
                broll_dec = None
    try:
        while True:
            buf = dec.stdout.read(fsize)
            if len(buf) < fsize:
                break
            src_t = idx / fps
            idx += 1
            if keeps:
                while keep_ptr < len(keeps) - 1 and src_t > keeps[keep_ptr][1]:
                    keep_ptr += 1
                ks, ke = keeps[keep_ptr]
                if not (ks <= src_t <= ke):
                    continue
                t = map_t(src_t)
            else:
                t = src_t
            img = Image.frombytes("RGB", (src_w, src_h), buf)
            style = cfg.get("style", "follow")
            pts = interp_kf_pts(face_kfs, src_t) if face_kfs else None
            z = zoom_at(src_t, dur, cfg.get("punch_times", []), cfg.get("zoom_strength", 1.0))
            if (layout == "split" or style == "split") and pts and len(pts) >= 2:
                halves = []
                for cx, cy in pts[:2]:
                    x, y, cw, ch = crop_rect(cx, cy, z, src_w, src_h)
                    halves.append(img.crop((x, y, x + cw, y + ch)).resize((540, 1920), Image.BILINEAR))
                frame = Image.new("RGB", (1080, 1920))
                frame.paste(halves[0], (0, 0))
                frame.paste(halves[1], (540, 0))
            elif layout == "blur":
                frame = blur_bg_frame(img, src_w, src_h)
            else:
                cx = pts[0][0] if pts else src_w * 0.5
                cy = pts[0][1] if pts else src_h * 0.42
                x, y, cw, ch = crop_rect(cx, cy, z, src_w, src_h)
                frame = img.crop((x, y, x + cw, y + ch)).resize((1080, 1920), Image.BILINEAR)
            draw = ImageDraw.Draw(frame)
            cap = caption_lines_at(cap_lines, t)
            wi = bisect.bisect_right(w_starts, t) - 1
            active = word_times[wi][2] if 0 <= wi < len(word_times) and word_times[wi][0] <= t <= word_times[wi][1] + 0.15 else None
            renderer.caption(draw, cap, active=active)
            renderer.hook(draw, hook, t, dur)
            # progress bar (top)
            pw = int(1080 * min(1.0, src_t / max(dur, 0.1)))
            draw.rectangle((0, 0, 1080, 8), fill=(35, 35, 45))
            draw.rectangle((0, 0, pw, 8), fill=(108, 92, 231))
            # B-roll PiP: visible first 3s and ~2.2s around each punch time
            if broll_dec and broll_size:
                dw, dh, bfps, bdur = broll_size
                show = (t < 3.0) or any(abs(t - pt) < 1.1 for pt in cfg.get("punch_times", []))
                if show:
                    try:
                        bbuf = broll_dec.stdout.read(dw * dh * 3)
                        if len(bbuf) == dw * dh * 3:
                            bimg = Image.frombytes("RGB", (dw, dh), bbuf)
                            # rounded-ish border: dark outline rect behind
                            draw.rectangle((716, 1150, 716 + dw + 8, 1150 + dh + 8), fill=(0, 0, 0))
                            frame.paste(bimg, (720, 1154))
                    except Exception:
                        pass
            if emoji_font and cfg.get("emoji"):
                try:
                    bob = int(10 * math.sin(t * 2.5))
                    draw.text((1040, 1790 + bob), cfg["emoji"], font=emoji_font, anchor="ra", embedded_color=True)
                except TypeError:
                    draw.text((1000, 1690), cfg["emoji"], font=emoji_font)
            enc.stdin.write(frame.tobytes())
    except Exception:
        try:
            enc.stdin.close()
        except Exception:
            pass
        enc.kill()
        raise
    finally:
        dec.stdout.close()
        dec.wait()
        if broll_dec:
            try:
                broll_dec.stdout.close()
                broll_dec.kill()
            except Exception:
                pass
    enc.stdin.close()
    enc.wait()
    if tmp_wav:
        try:
            os.remove(tmp_wav)
        except Exception:
            pass
    return out_path
