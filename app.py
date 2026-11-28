import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

from flask import Flask, jsonify, request, send_from_directory, send_file

import phone_pipeline

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024 * 1024  # 8 GB uploads

UPLOAD_LOCK = threading.Lock()


@app.route("/")
def index():
    return send_file(os.path.join(os.path.dirname(__file__), "static", "index.html"))


@app.route("/api/upload", methods=["POST"])
def upload():
    f = request.files.get("video")
    if not f or not f.filename:
        return jsonify({"error": "no video file"}), 400
    job_id = uuid.uuid4().hex[:12]
    job_dir = os.path.join(phone_pipeline.JOBS_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    ext = os.path.splitext(f.filename)[1] or ".mp4"
    src = os.path.join(job_dir, "source" + ext)
    f.save(src)
    notes = request.form.get("notes", "")
    phone_pipeline.start_job(src, job_id, notes, _num_clips())
    return jsonify({"id": job_id})


def _ytdlp_cmd():
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    return [sys.executable, "-m", "yt_dlp"]


def _num_clips():
    try:
        n = int(request.form.get("num_clips") or 0)
        return n if 1 <= n <= 12 else None
    except Exception:
        return None


def download_worker(job_id, url, notes, num_clips=None):
    job_dir = os.path.join(phone_pipeline.JOBS_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    job = phone_pipeline.JOBS[job_id]
    try:
        phone_pipeline.set_stage(job, "downloading video")
        out_tmpl = os.path.join(job_dir, "source.%(ext)s")
        cmd = _ytdlp_cmd() + [
            "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
            "--merge-output-format", "mp4",
            "--no-playlist",
            "-o", out_tmpl,
            "--no-warnings",
            url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout)[-1500:])
        src = None
        for fn in os.listdir(job_dir):
            if fn.startswith("source.") and fn.endswith((".mp4", ".mkv", ".webm")):
                src = os.path.join(job_dir, fn)
                break
        if not src:
            raise RuntimeError("download finished but no video file found")
        phone_pipeline.start_job(src, job_id, notes, num_clips)
    except Exception as e:
        job["error"] = str(e)
        phone_pipeline.set_stage(job, "error")


@app.route("/api/download", methods=["POST"])
def download():
    url = (request.form.get("url") or "").strip()
    if not url:
        return jsonify({"error": "no URL provided"}), 400
    job_id = uuid.uuid4().hex[:12]
    phone_pipeline.JOBS[job_id] = {"id": job_id, "stage": "queued", "detail": "", "error": None, "results": []}
    notes = request.form.get("notes", "")
    nc = _num_clips()
    threading.Thread(target=download_worker, args=(job_id, url, notes, nc), daemon=True).start()
    return jsonify({"id": job_id})


@app.route("/api/status/<job_id>")
def status(job_id):
    job = phone_pipeline.JOBS.get(job_id)
    if not job:
        return jsonify({"error": "unknown job"}), 404
    return jsonify({k: job.get(k) for k in ("stage", "detail", "error", "results")})


@app.route("/api/files/<job_id>/<path:fn>")
def files(job_id, fn):
    job_dir = os.path.join(phone_pipeline.JOBS_DIR, job_id)
    if fn.startswith("thumbnails/"):
        return send_from_directory(os.path.join(job_dir, "thumbnails"), fn.split("/", 1)[1])
    return send_from_directory(os.path.join(job_dir, "clips"), fn)


@app.route("/api/zip/<job_id>")
def download_zip(job_id):
    import io
    import zipfile
    job_dir = os.path.join(phone_pipeline.JOBS_DIR, job_id)
    clips = os.path.join(job_dir, "clips")
    thumbs = os.path.join(job_dir, "thumbnails")
    if not os.path.isdir(clips):
        return "no clips", 404
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(job_dir):
            for fn in files:
                if fn.endswith((".mp4", ".jpg", ".txt")) and "rough_" not in fn and "source" not in fn and fn != "audio.wav":
                    full = os.path.join(root, fn)
                    z.write(full, os.path.relpath(full, job_dir))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=f"clips_{job_id}.zip")


@app.route("/api/metadata/<job_id>/<name>")
def metadata(job_id, name):
    p = os.path.join(phone_pipeline.JOBS_DIR, job_id, "clips", name)
    if os.path.isfile(p):
        return send_file(p, mimetype="text/plain")
    return "not found", 404


if __name__ == "__main__":
    port = 5000
    host = socket.gethostbyname(socket.gethostname())
    print(f"\n  Phone clipper running!")
    print(f"  On this PC:   http://localhost:{port}")
    print(f"  On your phone (same WiFi): http://{host}:{port}\n")
    app.run(host="0.0.0.0", port=port, threaded=True)
