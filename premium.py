"""Premium feature gating. Free tier vs ad/key-unlocked premium."""
import json
import os
import sys

_frozen = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable) if _frozen else os.path.dirname(os.path.abspath(__file__))

PREMIUM_FILE = os.path.join(BASE_DIR, "premium.json")
KEYS_FILE = os.path.join(BASE_DIR, "premium_keys.txt")  # author adds sold/given keys here

LOCKED_FEATURES = ["clips_4_plus", "premium_layouts", "face_tracking", "broll", "zip_download", "editing_notes"]


def is_premium():
    if os.environ.get("CLIPPER_PREMIUM", "").strip() in ("1", "true", "yes"):
        return True
    try:
        return bool(json.load(open(PREMIUM_FILE)).get("unlocked"))
    except Exception:
        return False


def valid_key(key):
    key = (key or "").strip()
    if not key:
        return False
    try:
        for line in open(KEYS_FILE, encoding="utf-8"):
            if line.split("#")[0].strip() == key:
                return True
    except Exception:
        pass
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
    """Downgrade premium layouts for free users."""
    if layout in ("blur", "split") and not is_premium():
        return "crop"
    return layout or "crop"


def allow_notes(notes):
    return notes if is_premium() else ""
