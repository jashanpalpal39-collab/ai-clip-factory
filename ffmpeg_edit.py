"""ffmpeg+ASS fallback clip editor — no OpenCV needed. Center-crop 9:16, burned captions, hook text."""
import json
import math
import os
import re
import subprocess


def load_clip_words(words, start, end):
    inside = []
    for w in words:
        if w["end"] >= start and w["start"] <= end:
            t = w["word"].strip()
            if t:
                inside.append({"start": max(0.0, w["start"] - start), "end": w["end"] - start, "text": t})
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


def ass_time(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def esc_ass(text):
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def build_ass(captions, duration, hook, keywords, path, fonts_dir=None):
    kw = {k.strip(".,!?").lower() for k in keywords}
    cap_font = "Bebas Neue" if fonts_dir else "Arial"
    hook_font = "Anton" if fonts_dir else "Arial"
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{cap_font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,1,0,1,4,2,2,60,60,60,1
Style: Hook,{hook_font},84,&H0033CCFF,&H0033CCFF,&H00000000,&H96000000,1,0,0,0,100,100,2,0,1,5,3,8,60,340,1
Style: HookSub,{hook_font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,2,0,1,5,3,8,60,270,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if hook:
        lines = hook.split("\n")
        for i, ln in enumerate(lines):
            style = "Hook" if i == 0 else "HookSub"
            events.append(f"Dialogue: 2,{ass_time(0)},{ass_time(min(3.4, duration))},{style},,0,0,0,,{esc_ass(ln)}")
    for c in captions:
        parts = []
        for tok in c["text"].split(" "):
            clean = tok.strip(".,!?").lower()
            if clean in kw:
                parts.append("{\\c&H33CCFF&}" + esc_ass(tok) + "{\\c&HFFFFFF&}")
            else:
                parts.append(esc_ass(tok))
        events.append(f"Dialogue: 1,{ass_time(c['start'])},{ass_time(c['end'] + 0.08)},Cap,,0,0,0,,{' '.join(parts)}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")
    return path


def caption_lines_at(lines, t):
    import bisect
    starts = [l["start"] for l in lines]
    i = bisect.bisect_right(starts, t) - 1
    if i >= 0 and lines[i]["start"] <= t < lines[i]["end"] + 0.08:
        return lines[i]["text"]
    return None


def probe_size(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", video],
        capture_output=True, text=True).stdout.strip()
    try:
        w, h = out.split(",")[:2]
        return int(w), int(h)
    except Exception:
        return 1920, 1080


def edit_clip_ffmpeg(cfg, words, out_path):
    """cfg: name/input/source_start/keywords/hook. words: absolute-timed word dicts."""
    src = cfg["input"]
    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
        capture_output=True, text=True).stdout.strip() or 60)
    clip_words = [w for w in words if w["end"] >= cfg["source_start"] and w["start"] <= cfg["source_start"] + dur]
    captions = load_clip_words(clip_words, cfg["source_start"], cfg["source_start"] + dur + 0.5)
    ass_path = out_path + ".ass"
    import sys
    _frozen = getattr(sys, "frozen", False)
    _assets = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))) if _frozen else os.path.dirname(os.path.abspath(__file__))
    fonts_dir = os.path.join(_assets, "fonts")
    if not os.path.isdir(fonts_dir):
        fonts_dir = None
    build_ass(captions, dur, cfg.get("hook", ""), cfg.get("keywords", set()), ass_path, fonts_dir)
    w, h = probe_size(src)
    # center 9:16 crop
    if w / h > 9 / 16:
        cw = int(h * 9 / 16)
        vf = f"crop={cw}:{h},scale=1080:1920"
    else:
        ch = int(w * 16 / 9)
        vf = f"crop={w}:{ch},scale=1080:1920"
    ass_esc = ass_path.replace("\\", "/").replace(":", "\\:")
    if fonts_dir:
        fdir = fonts_dir.replace("\\", "/").replace(":", "\\:")
        vf += f",ass='{ass_esc}':fontsdir='{fdir}'"
    else:
        vf += f",ass='{ass_esc}'"
    cmd = [
        "ffmpeg", "-y", "-i", src,
        "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        out_path,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg edit failed: " + r.stderr[-1500:])
    os.remove(ass_path)
    return out_path
