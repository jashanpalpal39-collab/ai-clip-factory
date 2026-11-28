"""Pexels stock-footage B-roll: search + download clips for overlay."""
import json
import os
import urllib.parse
import urllib.request

import sys
_frozen = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable) if _frozen else os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = getattr(sys, "_MEIPASS", BASE_DIR) if _frozen else os.path.dirname(os.path.abspath(__file__))
ROOT = ASSETS_DIR


def pexels_key():
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        for p in (os.path.expanduser("~/clipper/pexels_key"), os.path.expanduser("~/.pexels_key"),
                  os.path.join(ROOT, "pexels_key"), os.path.join(BASE_DIR, "pexels_key")):
            try:
                key = open(p).read().strip()
                if key:
                    break
            except Exception:
                continue
    return key


def _get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def search_video(query, per_page=4):
    """Return list of dicts {url,width,height,duration} for portrait-friendly clips."""
    key = pexels_key()
    if not key:
        return []
    q = urllib.parse.quote(query)
    url = ("https://api.pexels.com/videos/search?query=" + q +
           "&per_page=" + str(per_page) + "&orientation=portrait")
    try:
        data = json.loads(_get(url, {"Authorization": key, "User-Agent": "Mozilla/5.0"}))
    except Exception:
        return []
    out = []
    for v in data.get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("height", 0) >= 720]
        if not files:
            continue
        f = min(files, key=lambda x: x.get("height", 9999))
        out.append({"url": f["link"], "width": f.get("width", 720), "height": f.get("height", 1280),
                    "duration": v.get("duration", 10)})
    return out


def download_broll(query, out_path, max_seconds=20):
    """Download a b-roll clip; returns out_path or None."""
    cands = search_video(query)
    if not cands:
        return None
    # prefer ~15-20s clips
    cands.sort(key=lambda c: abs(c["duration"] - 15))
    for c in cands[:2]:
        try:
            data = _get(c["url"], timeout=120)
            if len(data) < 50000:
                continue
            with open(out_path, "wb") as f:
                f.write(data)
            return out_path
        except Exception:
            continue
    return None
