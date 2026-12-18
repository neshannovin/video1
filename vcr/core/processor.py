"""FFmpeg command construction and execution (one video at a time; the GUI
runs several of them in parallel)."""
from __future__ import annotations

import os
import re
import subprocess
import threading

from .ffmpeg_utils import NO_WINDOW, ffmpeg_exe
from .models import Settings, VideoItem
from .planner import Assignment


def _even(v: float, lo: int = 2) -> int:
    return max(lo, int(round(v / 2.0)) * 2)


def unique_output_path(out_dir: str, stem: str, suffix: str) -> str:
    base = os.path.join(out_dir, f"{stem}{suffix}.mp4")
    if not os.path.exists(base):
        return base
    n = 2
    while True:
        cand = os.path.join(out_dir, f"{stem}{suffix}_{n}.mp4")
        if not os.path.exists(cand):
            return cand
        n += 1


def build_command(video: VideoItem, asg: Assignment, settings: Settings, rep_has_audio: bool,
                  out_path: str) -> list[str]:
    W, H = _even(settings.width), _even(settings.height)
    rx, ry, rw, rh = video.rect
    x = min(_even(rx * W, 0), W - 2) if rx > 0 else 0
    y = min(_even(ry * H, 0), H - 2) if ry > 0 else 0
    cw = min(_even(rw * W), W - x)
    ch = min(_even(rh * H), H - y)
    cw, ch = max(cw - cw % 2, 2), max(ch - ch % 2, 2)
    fps = settings.fps

    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-i", video.path]
    if asg.loop:
        cmd += ["-stream_loop", "-1"]
    if asg.start > 0:
        cmd += ["-ss", f"{asg.start:.2f}"]
    cmd += ["-i", asg.replacement]

    fc = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={fps}[base]",
          f"[1:v]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},setsar=1,fps={fps}[rep]"]

    use_sub = video.keep_sub
    sub_y = sub_h = 0
    if use_sub:
        sub_y = _even(video.sub_top * H, 0)
        sub_h = _even(y + ch - sub_y)
        if sub_h < 4 or sub_y + sub_h > H:
            use_sub = False
    if use_sub:
        fc.append("[base]split=2[b1][b2]")
        fc.append(f"[b1][rep]overlay={x}:{y}:shortest=1[o]")
        fc.append(f"[b2]crop={W}:{sub_h}:0:{sub_y}[sub]")
        fc.append(f"[o][sub]overlay=0:{sub_y}[v]")
    else:
        fc.append(f"[base][rep]overlay={x}:{y}:shortest=1[v]")

    has_a0 = video.info.has_audio
    mode = settings.audio_mode
    amap: list[str] = []
    if mode == "mix" and has_a0 and rep_has_audio:
        fc.append(f"[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=0:weights=1 {settings.mix_volume:.2f}[a]")
        amap = ["-map", "[a]"]
    elif mode == "replacement" and rep_has_audio:
        amap = ["-map", "1:a:0"]
    elif mode in ("original", "mix") and has_a0:
        amap = ["-map", "0:a:0"]
    elif mode == "replacement" and has_a0:
        amap = ["-map", "0:a:0"]

    cmd += ["-filter_complex", ";".join(fc), "-map", "[v]"] + amap
    cmd += ["-t", f"{video.info.duration:.3f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", settings.preset, "-crf", str(settings.crf),
            "-pix_fmt", "yuv420p"]
    if amap:
        cmd += ["-c:a", "aac", "-b:a", "160k", "-ar", "44100"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", out_path]
    return cmd


class Cancelled(Exception):
    pass


def run_job(cmd: list[str], total: float, on_progress, cancel: threading.Event, procs: list) -> None:
    """Runs one ffmpeg process, reporting progress 0..1. Raises on failure."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="replace")
    procs.append(p)
    errors: list[str] = []
    try:
        assert p.stdout is not None
        for line in p.stdout:
            if cancel.is_set():
                p.kill()
                raise Cancelled()
            line = line.strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    sec = int(line.split("=", 1)[1]) / 1_000_000
                    on_progress(min(sec / max(total, 0.1), 1.0))
                except ValueError:
                    pass
            elif line and not re.match(r"^[a-z_0-9]+=\S*$", line):
                errors.append(line)
        code = p.wait()
        if cancel.is_set():
            raise Cancelled()
        if code != 0:
            raise RuntimeError("\n".join(errors[-6:]) or f"ffmpeg exit code {code}")
    finally:
        if p.poll() is None:
            p.kill()
        if p in procs:
            procs.remove(p)
