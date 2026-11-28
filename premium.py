"""Premium feature gating. Free tier vs signed-key premium unlock."""
import hashlib
import json
import os
import re
import secrets
import sys

_frozen = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable) if _frozen else os.path.dirname(os.path.abspath(__file__))

PREMIUM_FILE = os.path.join(BASE_DIR, "premium.json")

# Secret embedded in the app — only keys signed with this validate.
_SECRET = "clipfactory-premium-v1-a9f3d2"

LOCKED_FEATURES = ["clips_4_plus", "premium_layouts", "face_tracking", "broll", "zip_download", "editing_notes"]


def _sig(code):
    return hashlib.sha256((_SECRET + "|" + code).encode()).hexdigest()[:10].upper()


def make_key():
    code = secrets.token_hex(3).upper()
    return f"CLIP-{code}-{_sig(code)}"


def valid_key(key):
    key = (key or "").strip().upper()
    m = re.fullmatch(r"CLIP-([0-9A-F]{6})-([0-9A-F]{10})", key)
    return bool(m) and m.group(2) == _sig(m.group(1))


def is_premium():
    if os.environ.get("CLIPPER_PREMIUM", "").strip() in ("1", "true", "yes"):
        return True
    try:
        return bool(json.load(open(PREMIUM_FILE)).get("unlocked"))
    except Exception:
        return False


def unlock(key):
    if not valid_key(key):
        return False
    try:
        json.dump({"unlocked": True}, open(PREMIUM_FILE, "w"))
        return True
    except Exception:
        return False


def clamp_clips(n):
    try:
        n = int(n)
    except Exception:
        n = 6
    n = max(1, min(12, n))
    return n if is_premium() or n <= 3 else 3


def allow_layout(layout):
    if layout in ("blur", "split") and not is_premium():
        return "crop"
    return layout or "crop"


def allow_notes(notes):
    return notes if is_premium() else ""
