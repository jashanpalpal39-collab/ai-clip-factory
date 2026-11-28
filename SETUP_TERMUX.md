# Phone Clipper — WORKING Setup (AI version)

Runs 100% on Android via Termux. Paste a YouTube link OR upload a video → get captioned 9:16 clips + titles + thumbnails.

## Current state (already done on this phone)

- Termux (F-Droid) installed, packages: python, ffmpeg, unzip, curl, yt-dlp, python-pillow
- Project in `~/clipper/`
- Groq API key saved in `~/clipper/groq_key`
- Gemini API key saved in `~/clipper/gemini_key` (optional, enables face tracking)
- `tur-repo` installed (optional)

## Daily usage

```bash
cd ~/clipper
python app.py        # or: bash start_clipper.sh
```

Then open Chrome → `localhost:5000`:

- **Paste a YouTube/video link** → Download & Generate Clips (yt-dlp downloads on phone)
- **Or upload a video file**
- Set clip count (1-12) and optional editing notes ("podcast style", "fast cuts", etc.)
- When done: preview clips, download individually, or **Download ALL (.zip)**

Keep Termux open while processing. `termux-wake-lock` recommended.

## How it works

1. ffmpeg extracts audio (or yt-dlp downloads the video first)
2. Groq free API transcribes (fast, accurate — key in `groq_key`)
3. AI picks clips: Gemini Vision → Groq LLM → keyword scoring (fallback chain).
   AI decides clip boundaries, length, titles, hooks, descriptions, hashtags, keywords, edit style, punch times
4. Video type detected (podcast/interview/solo) → style: follow (face-tracked) / split (two-person) / static
5. pillow_edit.py renders 9:16 with dynamic zoom, karaoke captions (current word highlights cyan),
   hook text overlay, loudness-normalized audio
6. Thumbnail + metadata (.txt) per clip; `/api/zip/<job>` bundles everything

## If Termux/app stops working

```bash
cd ~/clipper
python app.py
```

Keys are inside `~/clipper/groq_key` and `~/clipper/gemini_key` — do NOT delete them.
To recreate: `python -c "open('groq_key','w').write('YOUR_KEY')"` inside ~/clipper

## API notes

- Groq (console.groq.com → API Keys): free Whisper transcription + LLM clip selection
- Gemini (aistudio.google.com → API keys): free vision for face tracking. Model: gemini-3-flash-preview
- If rate-limited, wait or check consoles

## Speed expectations (phone)

- Download: depends on video length/connection
- Transcription + AI selection: ~1-2 min
- Render: ~2-4 min per clip on phone CPU (face tracking adds ~1 min/clip via Gemini)
- Keep phone plugged in, cool, Termux open
