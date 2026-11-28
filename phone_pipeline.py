"""Phone clipper pipeline: uploaded long video -> scored clip windows -> 9:16 captioned clips + metadata + thumbnails."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading

import premium

_frozen = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable) if _frozen else os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = getattr(sys, "_MEIPASS", BASE_DIR) if _frozen else os.path.dirname(os.path.abspath(__file__))
ROOT = ASSETS_DIR
JOBS_DIR = os.path.join(BASE_DIR, "phone_jobs")
CLIP_COUNT = int(os.environ.get("CLIP_COUNT", "6"))
WINDOW_LEN = float(os.environ.get("WINDOW_LEN", "45"))
WINDOW_STEP = float(os.environ.get("WINDOW_STEP", "10"))

os.makedirs(JOBS_DIR, exist_ok=True)


def run(cmd, cwd=None, stage=None, job=None):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd[:3])}\n{proc.stderr[-2000:]}")
    return proc


def set_stage(job, stage, detail=""):
    job["stage"] = stage
    job["detail"] = detail


def load_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    out.append(json.loads(line))
    return out


def parse_candidates(path):
    cands = []
    if not os.path.exists(path):
        return cands
    text = open(path, encoding="utf-8").read()
    blocks = re.split(r"\n(?=#\d+ )", text)
    for b in blocks:
        m = re.match(r"#\d+ score=([\d.\-]+) ([\d.]+)-([\d.]+)", b)
        if not m:
            continue
        score, start, end = float(m.group(1)), float(m.group(2)), float(m.group(3))
        tm = re.search(r"TEXT: (.*)", b, re.S)
        hits = re.search(r"hits=([^\s]+)", b)
        cands.append({
            "score": score, "start": start, "end": end,
            "hits": hits.group(1).split(",") if hits else [],
            "text": tm.group(1).strip() if tm else "",
        })
    return cands


def pick_windows(cands, n=CLIP_COUNT):
    chosen = []
    for c in sorted(cands, key=lambda x: -x["score"]):
        ok = True
        for p in chosen:
            ov = min(c["end"], p["end"]) - max(c["start"], p["start"])
            if ov > 0.4 * min(c["end"] - c["start"], p["end"] - p["start"]):
                ok = False
                break
        if ok:
            chosen.append(c)
        if len(chosen) >= n:
            break
    return sorted(chosen, key=lambda x: x["start"])


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    return [p.strip() for p in parts if p.strip()]


def _title_case(s):
    return " ".join(w.capitalize() for w in re.findall(r"[A-Za-z']+", s))


def make_hook(text, max_words=8):
    """Prefer a punchy question/exclamation sentence; fall back to leading words."""
    sents = split_sentences(text)
    best = None
    for s in sents[:5]:
        words = re.findall(r"[A-Za-z']+", s)
        if len(words) < 3 or len(words) > 12:
            continue
        score = abs(len(words) - 6)
        if "?" in s:
            score -= 2
        if "!" in s:
            score -= 1
        low = s.lower()
        if any(k in low for k in ("never", "always", "worst", "secret", "truth", "nobody", "everyone", "crazy", "insane")):
            score -= 2
        if best is None or score < best[0]:
            best = (score, words)
    words = (best[1] if best else [w for w in re.findall(r"[A-Za-z']+", text)][:8])[:max_words]
    if len(words) < 2:
        return ""
    words = [w.upper() for w in words]
    mid = (len(words) + 1) // 2
    return "\n".join([" ".join(words[:mid]), " ".join(words[mid:])]).strip()


def make_title(text):
    sents = split_sentences(text)
    for s in sents[:3]:
        words = re.findall(r"[A-Za-z']+", s)
        if 3 <= len(words) <= 12:
            return _title_case(" ".join(words))
    words = re.findall(r"[A-Za-z']+", text)[:10]
    if not words:
        return "Clip"
    return _title_case(" ".join(words))


TAG_POOL = {
    "grindr": "#cheating #caughtcheating", "cheat": "#cheating #relationshipdrama",
    "mother": "#family #asianparents", "father": "#family", "parent": "#family",
    "love": "#love #relationshipgoals", "married": "#marriage", "marriage": "#marriage",
    "money": "#money", "job": "#career", "school": "#school", "teacher": "#school",
    "funny": "#funny", "laugh": "#funny", "story": "#storytime",
}


def make_hashtags(text):
    low = text.lower()
    tags = []
    for k, v in TAG_POOL.items():
        if k in low and v not in tags:
            tags.append(v)
    base = "#shorts #viral #clip #fyp"
    extra = " ".join(t for pair in tags[:3] for t in pair.split())
    return (base + " " + extra).strip()


def make_description(text):
    clean = re.sub(r"\s+", " ", text).strip()
    snippet = clean[:400]
    if len(clean) > 400:
        snippet = snippet.rsplit(" ", 1)[0] + "…"
    return snippet + "\n\n" + make_hashtags(text)


def make_thumbnail(src_video, out_jpg, hook):
    """Grab a frame ~40% in and overlay the hook text."""
    from PIL import Image, ImageDraw, ImageFont
    font_candidates = []
    try:
        from auto_edit import FONT_PATH as _fp
        font_candidates.append(_fp)
    except Exception:
        pass
    font_candidates += [
        r"C:\Windows\Fonts\arialbd.ttf",
        "/system/fonts/Roboto-Bold.ttf",
        "/system/fonts/Roboto-Regular.ttf",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "font.ttf"),
    ]
    frame = out_jpg + ".tmp.jpg"
    dur = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src_video]).stdout.strip() or 30)
    run(["ffmpeg", "-y", "-v", "error", "-ss", str(dur * 0.4), "-i", src_video, "-frames:v", "1", "-q:v", "2", frame])
    pil = Image.open(frame).convert("RGB")
    W, H = pil.size
    d = ImageDraw.Draw(pil)
    lines = hook.split("\n") if hook else []
    if lines:
        font = None
        font_path_used = None
        for fp in font_candidates:
            try:
                font = ImageFont.truetype(fp, int(W * 0.08))
                font_path_used = fp
                break
            except Exception:
                continue
        if font:
            fs = font.size
            while max(d.textlength(l, font=font) for l in lines) > W * 0.86 and fs > 24:
                fs -= 2
                font = ImageFont.truetype(font_path_used, fs)
            pad = int(W * 0.04)
            line_h = int(fs * 1.15)
            box_h = line_h * len(lines) + pad * 2
            d.rectangle([0, 0, W, box_h], fill=(0, 0, 0))
            y = pad
            for l in lines:
                tw = d.textlength(l, font=font)
                x = (W - tw) / 2
                d.text((x + 2, y + 2), l, font=font, fill=(0, 0, 0), stroke_width=2, stroke_fill=(0, 0, 0))
                d.text((x, y), l, font=font, fill=(255, 255, 0))
                y += line_h
    pil.save(out_jpg, quality=92)
    os.remove(frame)


def transcribe_groq(audio_path, prefix):
    """Transcribe via Groq's free Whisper API. Returns (segments_path, words_path)."""
    import urllib.request
    import uuid as _uuid
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        for p in (os.path.expanduser("~/clipper/groq_key"), os.path.expanduser("~/.groq_key"), os.path.join(ROOT, "groq_key")):
            try:
                key = open(p).read().strip()
                if key:
                    break
            except Exception:
                continue
    if not key:
        raise RuntimeError("GROQ_API_KEY not set")
    boundary = "----clipper" + _uuid.uuid4().hex
    with open(audio_path, "rb") as f:
        audio_bytes = f.read()
    body = b""
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.wav\"\r\nContent-Type: audio/wav\r\n\r\n".encode() + audio_bytes + b"\r\n"
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nwhisper-large-v3-turbo\r\n".encode()
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\nverbose_json\r\n".encode()
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"timestamp_granularities[]\"\r\n\r\nword\r\n".encode()
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"timestamp_granularities[]\"\r\n\r\nsegment\r\n".encode()
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        data=body,
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode())
    segments_path = prefix + "_segments.jsonl"
    words_path = prefix + "_words.jsonl"
    with open(segments_path, "w", encoding="utf-8") as sf, open(words_path, "w", encoding="utf-8") as wf:
        for i, seg in enumerate(data.get("segments", [])):
            sf.write(json.dumps({"index": i, "start": seg["start"], "end": seg["end"], "text": seg["text"].strip()}, ensure_ascii=False) + "\n")
            for w in seg.get("words", []):
                wf.write(json.dumps({"start": w["start"], "end": w["end"], "word": w["word"]}, ensure_ascii=False) + "\n")
    with open(prefix + "_meta.json", "w", encoding="utf-8") as mf:
        json.dump({"language": data.get("language"), "duration": data.get("duration")}, mf)
    return segments_path, words_path


def gemini_api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        for p in (os.path.expanduser("~/clipper/gemini_key"), os.path.expanduser("~/.gemini_key"), os.path.join(ROOT, "gemini_key")):
            try:
                key = open(p).read().strip()
                if key:
                    break
            except Exception:
                continue
    return key


def gemini_select(segments, max_clips=6, notes=""):
    """Ask Gemini to pick engaging clip windows from the timestamped transcript.
    Returns list of {start,end,title,hook,description,hashtags,context} or None."""
    import urllib.request
    key = gemini_api_key()
    if not key:
        return None
    lines = []
    for s in segments:
        t = int(s["start"])
        lines.append(f"{t//60:02d}:{t%60:02d} {s['text'].strip()}")
    transcript = "\n".join(lines)
    if len(transcript) > 90000:
        transcript = transcript[:90000]
    prompt = SELECT_PROMPT.format(max_clips=max_clips, transcript=transcript, notes=notes or "none")
    last_err = None
    for model in ("gemini-3-flash-preview", "gemini-3.8-flash", "gemini-3-pro-preview"):
        url = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent?key=" + key
        body = json.dumps({
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"response_mime_type": "application/json", "temperature": 0.4},
        }).encode()
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        }, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode())
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return _parse_clip_json(text, segments, max_clips)
        except Exception as e:
            last_err = e
    raise last_err


SELECT_PROMPT = (
    "You are an expert short-form video editor and director. Below is a timestamped transcript of a long video. "
    "First detect the video_type: one of 'podcast' (2+ speakers/conversation), 'solo' (one speaker/storytime), "
    "'interview', 'gaming', 'tutorial', or 'other'.\n"
    "Then pick the most engaging moments for vertical short clips (TikTok/Reels/Shorts).\n"
    "Rules:\n"
    "- Each clip must be 25-75 seconds long, start and end on sentence/topic boundaries (never mid-sentence).\n"
    "- Prefer moments with hooks, conflict, emotion, jokes, stories, or strong opinions.\n"
    "- Return at most {max_clips} clips, best first.\n"
    "- For EACH clip choose an edit 'style': 'follow' (single face, face-tracking crop — default), "
    "'split' (two people side-by-side, use for podcast/interview with 2 visible speakers), or 'static' (no face tracking).\n"
    "- For EACH clip also choose a 'layout': 'crop' (fill 9:16, default), 'blur' (full frame on blurred background — best for podcasts/interviews/two people), "
    "or 'split' (same as style split).\n"
    "- Give each clip a 'score' (1-100 virality potential) and 1-2 'emoji' that fit the moment.\n"
    "- For each clip give: start/end in SECONDS, a catchy title (max 10 words), "
    "a 2-line hook text for a thumbnail (uppercase, max 6 words per line, separate lines with \\n), "
    "a 1-2 sentence description, relevant hashtags, 3-5 keywords to highlight in captions, "
    "and 'punch_times' (1-3 seconds within the clip for emphasis zooms).\n"
    "Also give 1-3 'broll' search keywords (short English phrases like 'city night', 'money cash', 'storm clouds') "
    "for relevant stock-footage cutaway overlays.\n"
    "EDITOR NOTES FROM USER (honor these if present): {notes}\n"
    "Return ONLY valid JSON in this exact shape:\n"
    '{{"video_type":"podcast","clips":[{{"start":0.0,"end":45.0,"title":"...","hook":"LINE1\\nLINE2","description":"...","hashtags":"#a #b","keywords":["word1"],"style":"follow","layout":"crop","score":85,"emoji":"😂","broll":["city night"],"punch_times":[12.0],"context":"first ~30 words"}}]}}\n\n'
    "TRANSCRIPT:\n{transcript}"
)


def _parse_clip_json(text, segments, max_clips):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
    except Exception:
        return None
    clips = parsed.get("clips") or []
    video_type = str(parsed.get("video_type", ""))
    seg_starts = sorted(s["start"] for s in segments)
    seg_ends = sorted(s["end"] for s in segments)

    def snap(vals, t, tol=6.0):
        c = [x for x in vals if abs(x - t) <= tol]
        return min(c, key=lambda x: abs(x - t)) if c else t

    out = []
    for c in clips:
        try:
            st = max(0.0, float(c["start"]))
            en = float(c["end"])
        except Exception:
            continue
        st, en = snap(seg_starts, st), snap(seg_ends, en)
        if en - st < 15 or en - st > 90:
            continue
        kws = c.get("keywords")
        pts = c.get("punch_times")
        out.append({
            "start": round(st, 2), "end": round(en, 2),
            "title": str(c.get("title", "")), "hook": str(c.get("hook", "")),
            "description": str(c.get("description", "")), "hashtags": str(c.get("hashtags", "")),
            "keywords": [str(k) for k in kws] if isinstance(kws, list) else [],
            "style": str(c.get("style", "follow")),
            "layout": str(c.get("layout", "crop")),
            "score": int(c.get("score") or 0) if str(c.get("score", "")).strip().isdigit() else 0,
            "emoji": str(c.get("emoji", "")),
            "broll": [str(b) for b in c.get("broll", [])][:3] if isinstance(c.get("broll"), list) else [],
            "punch_times": [float(x) for x in pts if isinstance(x, (int, float))] if isinstance(pts, list) else [],
            "video_type": video_type,
            "context": str(c.get("context", "")),
        })
        if len(out) >= max_clips:
            break
    return out or None


def groq_llm_key():
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        for p in (os.path.expanduser("~/clipper/groq_key"), os.path.expanduser("~/.groq_key"), os.path.join(ROOT, "groq_key")):
            try:
                key = open(p).read().strip()
                if key:
                    break
            except Exception:
                continue
    return key


def groq_select(segments, max_clips=6, notes=""):
    """Use Groq's free LLM (Llama) to pick clips — same API key as transcription."""
    import urllib.request
    key = groq_llm_key()
    if not key:
        return None
    lines = []
    for s in segments:
        t = int(s["start"])
        lines.append(f"{t//60:02d}:{t%60:02d} {s['text'].strip()}")
    transcript = "\n".join(lines)
    if len(transcript) > 90000:
        transcript = transcript[:90000]
    prompt = SELECT_PROMPT.format(max_clips=max_clips, transcript=transcript, notes=notes or "none")
    last_err = None
    for model in ("qwen/qwen3.8-27b", "llama-3.3-70b-versatile", "meta-llama/llama-4-scout-17b-16e-instruct", "openai/gpt-oss-120b"):
        body = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.4,
            "max_tokens": 4096,
            "response_format": {"type": "json_object"},
        }).encode()
        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions",
            data=body,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            },
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode())
            text = data["choices"][0]["message"]["content"]
            return _parse_clip_json(text, segments, max_clips)
        except Exception as e:
            last_err = e
    raise last_err


def process_job(job_id, src_path, job, notes="", num_clips=None):
    n_clips = premium.clamp_clips(num_clips) if num_clips else (3 if not premium.is_premium() else CLIP_COUNT)
    job_dir = os.path.join(JOBS_DIR, job_id)
    clips_dir = os.path.join(job_dir, "clips")
    thumbs_dir = os.path.join(job_dir, "thumbnails")
    os.makedirs(clips_dir, exist_ok=True)
    os.makedirs(thumbs_dir, exist_ok=True)

    # Face detector model is referenced by relative path inside auto_edit.
    onnx_src = os.path.join(ROOT, "face_detection_yunet_2023mar.onnx")
    onnx_dst = os.path.join(job_dir, "face_detection_yunet_2023mar.onnx")
    if os.path.exists(onnx_src) and not os.path.exists(onnx_dst):
        shutil.copy(onnx_src, onnx_dst)

    try:
        set_stage(job, "extracting audio")
        audio = os.path.join(job_dir, "audio.wav")
        run(["ffmpeg", "-y", "-v", "error", "-i", src_path, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", audio])

        set_stage(job, "transcribing (cloud API)")
        prefix = os.path.join(job_dir, "transcript")
        if os.environ.get("GROQ_API_KEY", "").strip():
            segs, words_path = transcribe_groq(audio, prefix)
        else:
            run([sys.executable, os.path.join(ROOT, "transcribe_batched.py"), audio, prefix,
                 "--model", os.environ.get("WHISPER_MODEL", "large-v3-turbo"),
                 "--batch-size", os.environ.get("WHISPER_BATCH", "8"), "--vad"])
            segs = prefix + "_segments.jsonl"
            words_path = prefix + "_words.jsonl"
        ai_clips = None
        if gemini_api_key():
            set_stage(job, "AI picking clips (Gemini)")
            try:
                ai_clips = gemini_select(load_jsonl(segs), max_clips=n_clips, notes=notes)
            except Exception as e:
                job["gemini_error"] = str(e)
                ai_clips = None
        if not ai_clips and groq_llm_key():
            set_stage(job, "AI picking clips (Groq LLM)")
            try:
                ai_clips = groq_select(load_jsonl(segs), max_clips=n_clips, notes=notes)
            except Exception as e:
                job["groq_llm_error"] = str(e)
                ai_clips = None
        if ai_clips:
            windows = [{"start": c["start"], "end": c["end"], "score": 0.0, "hits": [],
                        "text": c.get("context", ""), "meta": c} for c in ai_clips]
        else:
            set_stage(job, "scoring clip windows")
            cand_path = os.path.join(job_dir, "candidate_windows.txt")
            run([sys.executable, os.path.join(ROOT, "score_windows.py"), segs, cand_path, "80", str(WINDOW_LEN), str(WINDOW_STEP)])
            cands = parse_candidates(cand_path)
            if not cands:
                raise RuntimeError("no usable speech found in this video")
            windows = pick_windows(cands, n_clips)
        if not windows:
            raise RuntimeError("no clip windows selected")

        # pillow_edit has all features (jump cuts, blur, karaoke, emoji, broll).
        # cv2/auto_edit_v3 is legacy — only used if explicitly requested.
        use_cv2 = os.environ.get("USE_CV2", "0") == "1"
        job["editor"] = "cv2" if use_cv2 else "pillow"

        segments = load_jsonl(segs)
        all_words = load_jsonl(words_path)
        results = []

        for i, win in enumerate(windows, 1):
            set_stage(job, f"editing clip {i}/{len(windows)}", f"{win['start']:.0f}s - {win['end']:.0f}s")
            start, end = win["start"], win["end"]
            gm = win.get("meta") or {}
            clip_title = (gm.get("title") or "").strip() or make_title(win["text"])
            slug = re.sub(r"[^a-z0-9]+", "_", clip_title.lower())[:24].strip("_") or f"clip{i}"
            name = f"clip{i}_{slug}"
            rough = os.path.join(job_dir, f"rough_{i}.mp4")
            run(["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-to", str(end), "-i", src_path,
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-movflags", "+faststart", rough])

            clip_words = []
            for w in all_words:
                if w["end"] >= start and w["start"] <= end:
                    clip_words.append({"start": max(0.0, w["start"] - start), "end": w["end"] - start, "word": w["word"]})
            # probe duration for punch timing
            dur = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", rough]).stdout.strip() or (end - start))
            hook = (gm.get("hook") or "").replace("\\n", "\n").strip() or make_hook(win["text"])
            if gm.get("description"):
                desc = gm["description"].strip()
                if gm.get("hashtags") and gm["hashtags"].strip() not in desc:
                    desc = desc.rstrip() + "\n\n" + gm["hashtags"].strip()
            else:
                desc = make_description(win["text"])
            if gm.get("title"):
                title_final = gm["title"].strip()
            else:
                title_final = make_title(win["text"])
            keywords = {re.sub(r"[^a-z0-9']", "", h.lower()) for h in win["hits"] if h}
            if gm.get("keywords"):
                keywords |= {re.sub(r"[^a-z0-9']", "", str(k).lower()) for k in gm["keywords"]}
            if not keywords:
                keywords = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", title_final)[:5]}
            ai_punch = [p for p in (gm.get("punch_times") or []) if 0 <= p <= dur]
            cfg = {
                "name": name,
                "input": rough,
                "source_start": 0.0,
                "keywords": keywords,
                "punch_times": ai_punch or [dur * 0.45, max(0.0, dur - 5.0)],
                "zoom_strength": 1.0,
                "hook": hook,
                "style": (gm.get("style") or "follow") if premium.is_premium() else "follow",
                "layout": premium.allow_layout(gm.get("layout")),
                "emoji": (gm.get("emoji") or "").strip(),
                "broll": gm.get("broll") or [],
            }
            final = os.path.join(clips_dir, name + ".mp4")
            if use_cv2:
                old = os.getcwd()
                os.chdir(job_dir)
                sys.path.insert(0, ROOT)
                try:
                    import auto_edit_v3 as a3
                    from auto_edit_v2 import HOOKS
                    HOOKS[name] = hook
                    a3.PLANS[name] = [(0.0, 3.6, "blur"), (3.6, 999.0, "crop")]
                    clip_words = []
                    for w in all_words:
                        if w["end"] >= start and w["start"] <= end:
                            clip_words.append({"start": max(0.0, w["start"] - start), "end": w["end"] - start, "word": w["word"]})
                    a3.edit_clip_v3(cfg, clip_words)
                finally:
                    os.chdir(old)
                edited = os.path.join(job_dir, "clips_final_v3", name + "_9x16.mp4")
                shutil.move(edited, final)
            else:
                import pillow_edit as pe
                ff_cfg = dict(cfg)
                ff_cfg["source_start"] = start
                face_kfs = None
                gkey = gemini_api_key() if premium.is_premium() else None
                if gkey and dur < 120 and ff_cfg.get("style") != "static":
                    try:
                        set_stage(job, f"face tracking clip {i}/{len(windows)}")
                        fr = pe.gemini_face_track(rough, dur, gkey)
                        if fr:
                            sw, sh, _, _ = pe.probe(rough)
                            face_kfs = pe.norm_kfs_to_pixels(fr, sw, sh)
                    except Exception as e:
                        job.setdefault("face_errors", []).append(str(e)[:200])
                        face_kfs = None
                # B-roll: download one stock clip per video clip if keywords + key available
                broll_files = []
                try:
                    import pexels_broll
                    if premium.is_premium() and pexels_broll.pexels_key() and ff_cfg.get("broll"):
                        bp = os.path.join(job_dir, f"broll_{i}.mp4")
                        if pexels_broll.download_broll(ff_cfg["broll"][0], bp):
                            broll_files = [bp]
                except Exception:
                    broll_files = []
                ff_cfg["broll_files"] = broll_files
                pe.edit_clip_pil(ff_cfg, all_words, final, face_kfs)
            thumb = os.path.join(thumbs_dir, name + ".jpg")
            thumb_err = None
            try:
                make_thumbnail(final, thumb, hook)
            except Exception as e:
                thumb_err = str(e)

            meta = {
                "name": name,
                "source_range": [round(start, 2), round(end, 2)],
                "score": win["score"],
                "virality": gm.get("score") or 0,
                "layout": gm.get("layout") or "crop",
                "title": title_final,
                "thumbnail_text": hook.replace("\n", " "),
                "description": desc,
                "thumb_error": thumb_err,
            }
            with open(os.path.join(clips_dir, name + ".txt"), "w", encoding="utf-8") as f:
                f.write(f"TITLE: {meta['title']}\n\nTHUMBNAIL TEXT: {meta['thumbnail_text']}\n\nDESCRIPTION:\n{meta['description']}\n")
            results.append(meta)

        with open(os.path.join(job_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        job["results"] = results
        job["clips_dir"] = clips_dir
        set_stage(job, "done")
    except Exception as e:
        job["error"] = str(e)
        set_stage(job, "error")


def start_job(src_path, job_id, notes="", num_clips=None):
    job = {"id": job_id, "stage": "queued", "detail": "", "error": None, "results": [], "notes": notes}
    JOBS[job_id] = job
    t = threading.Thread(target=process_job, args=(job_id, src_path, job, notes, num_clips), daemon=True)
    t.start()
    return job


JOBS = {}
