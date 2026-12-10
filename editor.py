
import math
import wave
import subprocess
from pathlib import Path

import numpy as np


def run(args):
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner",
         "-loglevel", "error",
         "-filter_threads", "1"] + args,
        check=True,
        timeout=600
    )


def create_music(path, duration, bpm=128):
    rate = 22050
    beat = 60 / bpm

    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)

        for second in range(math.ceil(duration)):
            t = second + np.arange(rate) / rate
            phase = t % beat

            kick = (
                np.sin(2 * np.pi * (
                    48 * phase +
                    4 * (1 - np.exp(-30 * phase))
                ))
                * np.exp(-18 * phase)
            )

            notes = np.array([55, 65.41, 73.42, 49])
            freq = notes[
                (t / (beat * 4)).astype(int) % 4
            ]

            bass = (
                np.sin(2 * np.pi * freq * t)
                * np.exp(-4 * phase)
            )

            hat = (
                np.sin(2 * np.pi * 7300 * t)
                * np.exp(-70 * (t % (beat / 2)))
            )

            signal = (
                kick * 0.45 +
                bass * 0.20 +
                hat * 0.07
            )

            fade = np.clip(
                np.minimum(t / 0.15, (duration - t) / 0.5),
                0, 1
            )

            samples = (
                np.clip(signal * fade, -1, 1)
                * 32767
            ).astype("<i2")

            remaining = max(
                0, int((duration - second) * rate)
            )

            audio.writeframes(samples[:remaining].tobytes())


def smart_montage(
    video_path,
    output_path,
    total,
    length,
    find_highlights
):
    output_path = Path(output_path)

    bpm = 128 if length <= 15 else 120
    beat = 60 / bpm

    shot_length = beat * 4
    count = max(1, math.ceil(length / shot_length))

    starts = find_highlights(
        video_path,
        min(shot_length, total),
        count
    )

    if not starts:
        starts = [0.0]

    parts = []
    music = output_path.with_suffix(".wav")
    listing = output_path.with_suffix(".txt")
    joined = output_path.with_suffix(".joined.mp4")

    actual_duration = 0

    try:
        for i, start in enumerate(starts):
            duration = min(
                shot_length,
                total - start,
                length - actual_duration
            )

            if duration <= 0:
                break

            part = output_path.with_suffix(
                f".part{i}.mp4"
            )

            parts.append(part)

            filters = (
                "scale=854:480:"
                "force_original_aspect_ratio=decrease,"
                "pad=854:480:(ow-iw)/2:(oh-ih)/2,"
                "setsar=1,fps=25,"
                "eq=contrast=1.04:saturation=1.08,"
                "drawtext=text='bakurianiski.ge':"
                "fontsize=24:fontcolor=white@0.65:"
                "x=w-tw-16:y=16:"
                "shadowcolor=black@0.4:"
                "shadowx=1:shadowy=1"
            )

            run([
                "-ss", str(start),
                "-threads", "1",
                "-i", str(video_path),
                "-t", str(duration),
                "-vf", filters,
                "-an",
                "-c:v", "libx264",
                "-threads", "1",
                "-preset", "ultrafast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                str(part)
            ])

            actual_duration += duration

        listing.write_text(
            "\n".join(
                f"file '{p.name}'" for p in parts
            ),
            encoding="utf-8"
        )

        run([
            "-f", "concat",
            "-safe", "0",
            "-i", str(listing),
            "-c", "copy",
            str(joined)
        ])

        create_music(
            music,
            actual_duration,
            bpm
        )

        run([
            "-i", str(joined),
            "-i", str(music),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "128k",
            "-shortest",
            "-movflags", "+faststart",
            str(output_path)
        ])

    finally:
        for path in parts + [
            music, listing, joined
        ]:
            path.unlink(missing_ok=True)
