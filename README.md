# ⚡ AI Clip Factory — free AI clipper

**Turn any long video into viral 9:16 shorts — automatically.** AI picks the best moments, edits them like a pro, writes titles/hooks/descriptions, and generates thumbnails. Runs **100% locally** — no subscription, no watermark, no server.

![Windows](https://img.shields.io/badge/Windows-app-blue) ![Android](https://img.shields.io/badge/Android-Termux-green) ![License](https://img.shields.io/badge/license-MIT-yellow)

## 🎬 See it in action

Upload a podcast/interview/vlog → get back:

- ✂️ **AI-picked clips** — the AI director chooses the most engaging moments and decides each clip's length
- 🎙️ **Karaoke captions** — the spoken word highlights in real time
- 🔍 **Face-tracking & split-screen** — camera follows speakers; two-person podcasts get side-by-side layout
- ✂️ **Jump cuts** — dead air removed automatically
- 🎨 **3 layouts** — face-crop, blurred background, or split-screen (AI chooses per clip)
- 🎬 **B-roll** — stock footage overlays at the right moments
- 📝 **Full metadata** — titles, hooks, descriptions, hashtags, thumbnail text + images
- 🔢 **Virality score** — every clip rated 1–100

## ⬇️ Download the app (Windows)

- **AI clip selection** — Groq/Gemini LLM reads the transcript and picks the best moments, decides clip length, cuts on sentence boundaries
- **Editing director** — detects podcast / interview / solo / gaming, applies face-tracking crop, two-person split-screen, or blurred background
- **Jump cuts** — silences auto-removed for tight pacing
- **Karaoke captions** — spoken word highlights in real time, bold custom fonts
- **Animations** — hook slide-in, floating emoji, progress bar, dynamic zoom/punch-ins
- **B-roll** — optional Pexels stock footage overlays (free API key)
- **Metadata** — AI-written titles, descriptions, hashtags, thumbnail text + thumbnail images
- **YouTube link OR file upload**, choose 1–12 clips, custom editing notes ("podcast style", "fast cuts")
- **Download all as ZIP**

## Download the app (Windows)

**[⬇ Download AIClipFactory-Windows.zip](https://github.com/jashanpalpal39-collab/ai-clip-factory/releases/download/v1.0.0/AIClipFactory-Windows.zip)**

Extract the zip → double-click `AIClipFactory.exe` → the clipper opens in your browser automatically. No Python install needed.

## Quick start (from source)

```bash
pip install flask pillow
# ffmpeg must be installed: https://ffmpeg.org/download.html
python app.py
```

Open **http://localhost:5000**, drop a video (or paste a link), click Generate.

### API keys (all free — optional but recommended)

Create these files next to `app.py` (one key per file):

| File | Get it from | Enables |
|---|---|---|
| `groq_key` | [console.groq.com](https://console.groq.com) → API Keys | Whisper transcription + AI clip picking |
| `gemini_key` | [aistudio.google.com](https://aistudio.google.com/apikey) | Face tracking, vision |
| `pexels_key` | [pexels.com/api](https://www.pexels.com/api/) | Stock B-roll footage |

Without keys it falls back to slower local transcription (needs `faster-whisper`).

## Android (Termux)

See [SETUP_TERMUX.md](SETUP_TERMUX.md) — runs fully on-phone.

## Project structure

```
app.py               Flask server + API
phone_pipeline.py    orchestration: transcribe → AI select → edit → metadata
pillow_edit.py       main renderer (jump cuts, karaoke, layouts, b-roll, animations)
pexels_broll.py      stock footage downloader
ffmpeg_edit.py       ffmpeg-only fallback editor
score_windows.py     keyword-based clip scorer (fallback)
transcribe_batched.py local faster-whisper transcription
static/index.html    mobile-friendly web UI
fonts/               caption + hook fonts
```

## Notes

- Rendering is CPU-bound: a 5-min video ≈ 10–25 min depending on clips. Keep the machine awake.
- YouTube link download uses yt-dlp — for personal use. Respect the source site's terms.
- MIT License.
