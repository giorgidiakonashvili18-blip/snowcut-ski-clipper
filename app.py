import os
import uuid
import subprocess
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, render_template, request, redirect, url_for, flash, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret")
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", "/tmp/ski-clipper"))
UPLOAD_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "clips"
LOGO_PATH = Path(os.environ.get("LOGO_PATH", str(DATA_DIR / "logo.png")))
for folder in (UPLOAD_DIR, OUTPUT_DIR, LOGO_PATH.parent):
    folder.mkdir(parents=True, exist_ok=True)

ALLOWED_VIDEO = {".mp4", ".mov", ".m4v", ".avi"}
ALLOWED_LOGO = {".png", ".jpg", ".jpeg", ".webp"}

def run_ffmpeg(args):
    result = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"] + args,
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1200:] or "FFmpeg processing failed")

def duration_seconds(path):
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    cap.release()
    if fps <= 0 or frames <= 0:
        raise ValueError("ვიდეოს წაკითხვა ვერ მოხერხდა. სცადე MP4 ფაილი.")
    return frames / fps

def find_highlights(video_path, clip_len, count):
    """Ranks short time windows by visual motion. This is a practical MVP,
    not semantic AI: it cannot understand tricks, falls, or skiing technique."""
    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    total_seconds = total_frames / fps
    if total_seconds < clip_len:
        cap.release()
        return [0.0]

    sample_every = max(1, int(fps * 0.5))  # sample twice per second
    scores = []
    previous = None
    frame_index = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if frame_index % sample_every == 0:
            small = cv2.resize(frame, (320, 180))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            if previous is not None:
                diff = cv2.absdiff(gray, previous)
                # Robust average motion score; ignores tiny sensor noise.
                score = float(np.mean(np.maximum(diff.astype(np.float32) - 8, 0)))
                scores.append((frame_index / fps, score))
            previous = gray
        frame_index += 1
    cap.release()

    if not scores:
        return [0.0]
    step = 0.5
    starts = np.arange(0, max(0, total_seconds - clip_len) + 0.001, step)
    ranked = []
    for start in starts:
        vals = [s for t, s in scores if start <= t < start + clip_len]
        score = float(np.mean(vals)) if vals else 0.0
        ranked.append((score, float(start)))
    ranked.sort(reverse=True)

    chosen = []
    for _, start in ranked:
        # Keep clips separated so the result is not several copies of one moment.
        if all(abs(start - other) >= clip_len * 0.75 for other in chosen):
            chosen.append(start)
        if len(chosen) >= count:
            break
    return sorted(chosen or [0.0])

def make_clip(video_path, start, length, output_path):
    # Logo is scaled to 18% of video width and placed top-right with padding.
    if LOGO_PATH.exists():
        filter_graph = (
            "[1:v]scale=iw*0.18:-1[logo];"
            "[0:v][logo]overlay=W-w-24:24:format=auto[v]"
        )
        run_ffmpeg([
            "-ss", str(start), "-i", str(video_path), "-i", str(LOGO_PATH),
            "-t", str(length), "-filter_complex", filter_graph,
            "-map", "[v]", "-map", "0:a?", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "23", "-c:a", "aac",
            "-movflags", "+faststart", str(output_path)
        ])
    else:
        run_ffmpeg([
            "-ss", str(start), "-i", str(video_path), "-t", str(length),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-movflags", "+faststart", str(output_path)
        ])

@app.route("/", methods=["GET"])
def home():
    return render_template("index.html", has_logo=LOGO_PATH.exists())

@app.route("/logo", methods=["POST"])
def upload_logo():
    file = request.files.get("logo")
    if not file or not file.filename:
        flash("აირჩიე ლოგოს ფაილი.")
        return redirect(url_for("home"))
    ext = Path(secure_filename(file.filename)).suffix.lower()
    if ext not in ALLOWED_LOGO:
        flash("ლოგო უნდა იყოს PNG, JPG ან WEBP.")
        return redirect(url_for("home"))
    temp = LOGO_PATH.with_suffix(".upload")
    file.save(temp)
    temp.replace(LOGO_PATH)
    flash("ლოგო შენახულია და შემდეგ კლიპებზეც ავტომატურად დაედება.")
    return redirect(url_for("home"))

@app.route("/create", methods=["POST"])
def create():
    file = request.files.get("video")
    if not file or not file.filename:
        flash("ჯერ აირჩიე ვიდეო.")
        return redirect(url_for("home"))
    ext = Path(secure_filename(file.filename)).suffix.lower()
    if ext not in ALLOWED_VIDEO:
        flash("ვიდეო უნდა იყოს MP4, MOV, M4V ან AVI.")
        return redirect(url_for("home"))

    try:
        clip_len = max(5, min(30, int(request.form.get("clip_len", 12))))
        count = max(1, min(8, int(request.form.get("count", 3))))
        job = uuid.uuid4().hex[:10]
        video_path = UPLOAD_DIR / f"{job}{ext}"
        file.save(video_path)
        total = duration_seconds(video_path)
        clip_len = min(clip_len, max(5, int(total)))
        starts = find_highlights(video_path, clip_len, count)
        made = []
        for i, start in enumerate(starts, 1):
            out_name = f"{job}_highlight_{i}.mp4"
            make_clip(video_path, start, clip_len, OUTPUT_DIR / out_name)
            made.append(out_name)
        return render_template("results.html", clips=made, job=job)
    except Exception as exc:
        flash(f"ვიდეოს დამუშავება ვერ მოხერხდა: {exc}")
        return redirect(url_for("home"))

@app.route("/clips/<path:filename>")
def download_clip(filename):
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=True)

@app.get("/health")
def health():
    return {"status": "ok"}

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
