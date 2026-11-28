#!/data/data/com.termux/files/usr/bin/bash
# One-command clipper starter — run: bash start_clipper.sh
cd "$(dirname "$0")"
if ! curl -s -m 3 -o /dev/null http://127.0.0.1:5000/; then
  python app.py
else
  echo "Clipper already running -> http://localhost:5000"
fi
