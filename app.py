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

ALLOWED_VIDEO = {".mp4", ".mov", ".m4v", ".avi"}
ALLOWED_LOGO = {".png", ".jpg", ".jpeg", ".webp"}

processing_lock = threading.Lock()


def run_ffmpeg(args):
    result = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-filter_threads", "1", "-filter_complex_threads", "1"] + args,
        capture_output=True,
        text=True,
        timeout=600
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1000:] or "FFmpeg failed")


def duration_seconds(path):
    result = subprocess.check_output([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path)
    ], text=True, timeout=30)

    return float(result.strip())


def find_highlights(video_path, clip_len, count):
    total = duration_seconds(video_path)

    if total <= clip_len:
        return [0.0]

    width, height = 160, 90
    frame_size = width * height

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-threads", "1", "-i", str(video_path),
        "-filter_threads", "1",
        "-vf", "fps=2,scale=160:90,format=gray",
        "-an", "-sn", "-threads", "1",
        "-f", "rawvideo", "pipe:1"
    ]

    scores = []
    previous = None
    index = 0

    with subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL
    ) as process:
        try:
            while True:
                raw = process.stdout.read(frame_size)

                if len(raw) != frame_size:
                    break

                frame = np.frombuffer(
                    raw, dtype=np.uint8
                ).astype(np.int16)

                if previous is not None:
                    diff = np.abs(frame - previous)
                    score = float(np.maximum(diff - 8, 0).mean())
                    scores.append((index / 2, score))

                previous = frame
                index += 1
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
            process.wait()

    if not scores:
        return [0.0]

    ranked = []

    for start in np.arange(0, total - clip_len + 0.001, 0.5):
        values = [
            score for t, score in scores
            if start <= t < start + clip_len
        ]

        ranked.append((
            float(np.mean(values)) if values else 0,
            float(start)
        ))

    ranked.sort(reverse=True)
    chosen = []

    for _, start in ranked:
        if all(
            abs(start - other) >= clip_len * 0.75
            for other in chosen
        ):
            chosen.append(start)

        if len(chosen) >= count:
            break

    return sorted(chosen or [0.0])


def make_clip(video_path, start, length, output_path):
    args = [
        "-ss", str(start),
        "-threads", "1",
        "-i", str(video_path)
    ]

    scale = (
        "scale=w='min(1280,iw)':h='min(720,ih)'"
        ":force_original_aspect_ratio=decrease"
        ":force_divisible_by=2"
    )

    if LOGO_PATH.exists():
        args += [
            "-threads", "1",
            "-i", str(LOGO_PATH),
            "-filter_complex",
            f"[0:v]{scale},fps=30[base];"
            "[1:v]format=rgba[logo];"
            "[logo][base]scale2ref=w=main_w*0.18:h=ow/mdar[l][b];"
            "[b][l]overlay=W-w-16:16[v]",
            "-map", "[v]",
            "-map", "0:a?"
        ]
    else:
        args += [
            "-vf", scale + ",fps=30",
            "-map", "0:v:0",
            "-map", "0:a?"
        ]

    args += [
        "-t", str(length),
        "-c:v", "libx264",
        "-threads", "1",
        "-preset", "ultrafast",
        "-crf", "25",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "96k",
        "-movflags", "+faststart",
        str(output_path)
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
        flash("აირჩიე ლოგოს ფაილი.")
        return redirect(url_for("home"))

    ext = Path(secure_filename(file.filename)).suffix.lower()

    if ext not in ALLOWED_LOGO:
        flash("ლოგო უნდა იყოს PNG, JPG ან WEBP.")
        return redirect(url_for("home"))

    temp = LOGO_PATH.with_name(uuid.uuid4().hex + ext)
    file.save(temp)

    try:
        run_ffmpeg([
            "-threads", "1", "-i", str(temp),
            "-vf", "scale=512:512:force_original_aspect_ratio=decrease",
            "-frames:v", "1", "-threads", "1",
            "-c:v", "png", "-pix_fmt", "rgba",
            str(LOGO_PATH)
        ])
        flash("ლოგო წარმატებით შეინახა.")
    except Exception:
        flash("ლოგოს დამუშავება ვერ მოხერხდა.")
    finally:
        temp.unlink(missing_ok=True)

    return redirect(url_for("home"))


@app.post("/create")
def create():
    file = request.files.get("video")

    if not file or not file.filename:
        flash("ჯერ აირჩიე ვიდეო.")
        return redirect(url_for("home"))

    ext = Path(secure_filename(file.filename)).suffix.lower()

    if ext not in ALLOWED_VIDEO:
        flash("ვიდეო უნდა იყოს MP4, MOV, M4V ან AVI.")
        return redirect(url_for("home"))

    if not processing_lock.acquire(blocking=False):
        flash("სხვა ვიდეო მუშავდება. ცოტა ხანში სცადე.")
        return redirect(url_for("home"))

    video_path = None

    try:
        clip_len = max(5, min(30, int(request.form.get("clip_len", 12))))
        count = max(1, min(8, int(request.form.get("count", 3))))

        job = uuid.uuid4().hex[:10]
        video_path = UPLOAD_DIR / f"{job}{ext}"
        file.save(video_path)

        print("Video uploaded:", job, flush=True)

        total = duration_seconds(video_path)
        clip_len = min(clip_len, total)

        starts = find_highlights(video_path, clip_len, count)
        made = []

        for i, start in enumerate(starts, 1):
            out_name = f"{job}_highlight_{i}.mp4"

            print("Creating clip:", i, flush=True)

            make_clip(
                video_path,
                start,
                clip_len,
                OUTPUT_DIR / out_name
            )

            made.append(out_name)

        print("Processing completed:", job, flush=True)

        return render_template(
            "results.html",
            clips=made,
            job=job
        )

    except Exception as exc:
        print("Processing error:", str(exc), flush=True)
        flash("ვიდეოს დამუშავება ვერ მოხერხდა: " + str(exc))
        return redirect(url_for("home"))

    finally:
        if video_path is not None:
            video_path.unlink(missing_ok=True)

        processing_lock.release()


@app.get("/clips/<path:filename>")
def download_clip(filename):
    return send_from_directory(
        OUTPUT_DIR,
        filename,
        as_attachment=True
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.errorhandler(413)
def too_large(error):
    flash("ვიდეოს ზომა 200 MB-ს არ უნდა აღემატებოდეს.")
    return redirect(url_for("home"))


@app.get("/preview/<path:filename>")
def preview_clip(filename):
    return send_from_directory(
        OUTPUT_DIR,
        filename,
        mimetype="video/mp4",
        as_attachment=False,
        conditional=True
    )

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        threaded=True
    )
