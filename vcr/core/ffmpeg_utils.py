"""Helpers around the bundled FFmpeg binary."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_FFMPEG_CACHE: str | None = None


def ffmpeg_exe() -> str:
    global _FFMPEG_CACHE
    if _FFMPEG_CACHE:
        return _FFMPEG_CACHE
    try:
        import imageio_ffmpeg

        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.exists(p):
            _FFMPEG_CACHE = p
            return p
    except Exception:
        pass
    base = getattr(sys, "_MEIPASS", None)
    if base:
        for root, _dirs, files in os.walk(base):
            for f in files:
                low = f.lower()
                if low.startswith("ffmpeg") and (low.endswith(".exe") or "." not in low):
                    _FFMPEG_CACHE = os.path.join(root, f)
                    return _FFMPEG_CACHE
    found = shutil.which("ffmpeg")
    if found:
        _FFMPEG_CACHE = found
        return found
    raise RuntimeError("FFmpeg پیدا نشد")


@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool


def probe(path: str) -> MediaInfo:
    p = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", path],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    text = p.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        raise ValueError("فایل ویدیویی معتبر نیست: " + os.path.basename(path))
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    vline = next((ln for ln in text.splitlines() if "Video:" in ln and "Stream" in ln), None)
    if vline is None:
        raise ValueError("این فایل ویدیو ندارد: " + os.path.basename(path))
    sz = re.search(r",\s*(\d{2,5})x(\d{2,5})", vline)
    if not sz:
        raise ValueError("اندازه ویدیو خوانده نشد")
    w, h = int(sz.group(1)), int(sz.group(2))
    fm = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
    fps = float(fm.group(1)) if fm else 30.0
    rot = re.search(r"rotation of (-?\d+(?:\.\d+)?) degrees", text)
    if rot and int(round(abs(float(rot.group(1))))) % 180 == 90:
        w, h = h, w
    has_audio = any("Audio:" in ln and "Stream" in ln for ln in text.splitlines())
    return MediaInfo(duration=duration, width=w, height=h, fps=fps, has_audio=has_audio)


def grab_frame_png(path: str, t: float, max_w: int | None = None) -> bytes | None:
    args = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1"]
    if max_w:
        args += ["-vf", f"scale={max_w}:-2"]
    args += ["-f", "image2pipe", "-vcodec", "png", "-"]
    p = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    return p.stdout if p.stdout else None
