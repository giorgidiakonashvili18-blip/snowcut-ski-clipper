
import os
import uuid
import subprocess
import threading
from pathlib import Path

import numpy as np
from flask import Flask, render_template, request, redirect, url_for, flash, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret")
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024

DATA_DIR = Path(os.environ.get("DATA_DIR", "/tmp/ski-clipper"))
UPLOAD_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "clips"
LOGO_PATH = Path(os.environ.get("LOGO_PATH", str(DATA_DIR / "logo.png")))

for folder in (UPLOAD_DIR, OUTPUT_DIR, LOGO_PATH.parent):
    folder.mkdir(parents=True, exist_ok=True)

processing_lock = threading.Lock()

ALLOWED_VIDEO = {".mp4", ".mov", ".m4v", ".avi"}
ALLOWED_LOGO = {".png", ".jpg", ".jpeg", ".webp"}


def run_ffmpeg(args):
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner",
            "-loglevel", "error",
            "-filter_threads", "1",
            "-filter_complex_threads", "1"
        ] + args,
        capture_output=True,
        text=True,
        timeout=600
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1500:])


def duration_seconds(path):
    result = subprocess.check_output([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path)
    ], text=True, timeout=30)

    duration = float(result.strip())

    if not np.isfinite(duration) or duration <= 0:
        raise ValueError("ვიდეოს წაკითხვა ვერ მოხერხდა.")

    return duration


def find_highlights(path, length, count):
    total = duration_seconds(path)

    if total <= length:
        return [0.0]

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-threads", "1",
        "-i", str(path),
        "-filter_threads", "1",
        "-vf", "fps=2,scale=128:72,format=gray",
        "-an", "-sn",
        "-threads", "1",
        "-f", "rawvideo", "pipe:1"
    ]

    scores = []
    previous = None

    with subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL
    ) as process:

        try:
            while True:
                raw = process.stdout.read(128 * 72)

                if len(raw) != 128 * 72:
                    break

                frame = np.frombuffer(
                    raw, dtype=np.uint8
                ).astype(np.int16)

                if previous is not None:
                    diff = np.abs(frame - previous)
                    scores.append(
                        float(np.maximum(diff - 8, 0).mean())
                    )

                previous = frame

            if process.wait() != 0:
                raise RuntimeError("ვიდეოს ანალიზი ვერ მოხერხდა.")

        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    if not scores:
        return [0.0]

    window = min(len(scores), max(1, int(length * 2)))

    averages = np.convolve(
        scores,
        np.ones(window) / window,
        mode="valid"
    )

    ranked = np.argsort(averages)[::-1]
    chosen = []

    for index in ranked:
        start = min(float(index) / 2, total - length)

        if all(
            abs(start - other) >= length * 0.75
            for other in chosen
        ):
            chosen.append(start)

        if len(chosen) >= count:
            break

    return sorted(chosen or [0.0])


def make_clip(path, start, length, output):

    args = [
        "-ss", str(start),
        "-threads", "1",
        "-i", str(path)
    ]

    scale = (
        "scale=w='min(854,iw)':h='min(480,ih)'"
        ":force_original_aspect_ratio=decrease"
        ":force_divisible_by=2"
    )

    if LOGO_PATH.exists():

        print("Adding logo:", LOGO_PATH, flush=True)

        args += [
            "-threads", "1",
            "-i", str(LOGO_PATH),

            "-filter_complex",

            f"[0:v]{scale},fps=25[base];"
            "[1:v]scale=110:-1,format=rgba[logo];"
            "[base][logo]overlay=W-w-12:12:"
            "eof_action=repeat[v]",

            "-map", "[v]",
            "-map", "0:a:0?"
        ]

    else:

        print("WARNING: Logo not found", flush=True)

        args += [
            "-vf", scale + ",fps=25",
            "-map", "0:v:0",
            "-map", "0:a:0?"
        ]

    args += [
        "-t", str(length),
        "-c:v", "libx264",
        "-threads", "1",
        "-preset", "ultrafast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "96k",
        "-movflags", "+faststart",
        str(output)
    ]

    run_ffmpeg(args)


@app.get("/")
def home():
    return render_template(
        "index.html",
        has_logo=LOGO_PATH.exists()
    )


@app.post("/logo")
def upload_logo():

    file = request.files.get("logo")

    if not file or not file.filename:
        flash("აირჩიე ლოგო.")
        return redirect(url_for("home"))

    ext = Path(secure_filename(file.filename)).suffix.lower()

    if ext not in ALLOWED_LOGO:
        flash("აირჩიე PNG, JPG ან WEBP.")
        return redirect(url_for("home"))

    if not processing_lock.acquire(blocking=False):
        flash("დაელოდე ვიდეოს დამუშავებას.")
        return redirect(url_for("home"))

    temp = LOGO_PATH.parent / (uuid.uuid4().hex + ext)
    new_logo = LOGO_PATH.parent / (uuid.uuid4().hex + ".png")

    try:
        file.save(temp)

        run_ffmpeg([
            "-threads", "1",
            "-i", str(temp),
            "-vf", "scale=512:512:force_original_aspect_ratio=decrease",
            "-frames:v", "1",
            "-threads", "1",
            "-c:v", "png",
            "-pix_fmt", "rgba",
            str(new_logo)
        ])

        new_logo.replace(LOGO_PATH)

        print("LOGO SAVED:", LOGO_PATH, flush=True)
        flash("ლოგო წარმატებით შეინახა.")

    except Exception as exc:
        print("LOGO ERROR:", exc, flush=True)
        flash("ლოგოს შეცდომა: " + str(exc))

    finally:
        temp.unlink(missing_ok=True)
        new_logo.unlink(missing_ok=True)
        processing_lock.release()

    return redirect(url_for("home"))


@app.post("/create")
def create():

    file = request.files.get("video")

    if not file or not file.filename:
        flash("აირჩიე ვიდეო.")
        return redirect(url_for("home"))

    ext = Path(secure_filename(file.filename)).suffix.lower()

    if ext not in ALLOWED_VIDEO:
        flash("ვიდეოს ფორმატი არასწორია.")
        return redirect(url_for("home"))

    if not processing_lock.acquire(blocking=False):
        flash("სხვა ვიდეო მუშავდება.")
        return redirect(url_for("home"))

    path = None

    try:
        length = max(5, min(30, int(
            request.form.get("clip_len", 12)
        )))

        count = max(1, min(8, int(
            request.form.get("count", 3)
        )))

        job = uuid.uuid4().hex[:10]
        path = UPLOAD_DIR / (job + ext)

        file.save(path)

        print("VIDEO UPLOADED:", job, flush=True)
        print("LOGO EXISTS:", LOGO_PATH.exists(), flush=True)

        total = duration_seconds(path)
        length = min(length, total)

        starts = find_highlights(path, length, count)
        made = []

        for i, start in enumerate(starts, 1):

            name = f"{job}_highlight_{i}.mp4"

            print("CREATING CLIP:", i, start, flush=True)

            make_clip(
                path,
                start,
                length,
                OUTPUT_DIR / name
            )

            made.append(name)

        print("VIDEO READY:", job, flush=True)

        return render_template(
            "results.html",
            clips=made,
            job=job
        )

    except Exception as exc:
        print("VIDEO ERROR:", exc, flush=True)
        flash("ვიდეოს შეცდომა: " + str(exc))
        return redirect(url_for("home"))

    finally:
        if path is not None:
            path.unlink(missing_ok=True)

        processing_lock.release()


@app.get("/clips/<path:filename>")
def download_clip(filename):
    return send_from_directory(
        OUTPUT_DIR,
        filename,
        as_attachment=True
    )


@app.get("/preview/<path:filename>")
def preview_clip(filename):
    return send_from_directory(
        OUTPUT_DIR,
        filename,
        mimetype="video/mp4",
        conditional=True
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.errorhandler(413)
def too_large(error):
    flash("ვიდეო 200 MB-ზე დიდი არ უნდა იყოს.")
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        threaded=True
    )
