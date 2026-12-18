"""Automatic detection of the cut line (border between the top clip and the
presenter at the bottom) and of a subtitle bar sitting right under it."""
from __future__ import annotations

import io
import subprocess

import numpy as np
from PIL import Image

from .ffmpeg_utils import NO_WINDOW, MediaInfo, ffmpeg_exe


def _gray_frame(path: str, t: float, w: int, h: int):
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
        "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
        "-vf", f"scale={w}:{h}", "-f", "image2pipe", "-vcodec", "png", "-",
    ]
    p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if not p.stdout:
        return None
    try:
        img = Image.open(io.BytesIO(p.stdout)).convert("L")
    except Exception:
        return None
    return np.asarray(img, dtype=np.float32)


def detect_layout(path: str, info: MediaInfo, samples: int = 12) -> dict | None:
    """Returns dict(boundary, bottom, has_subtitle, confidence) in 0..1 fractions
    of the frame height, or None when nothing reliable was found."""
    W = 480
    H = int(round(W * info.height / info.width / 2)) * 2
    ts = [info.duration * (0.04 + 0.92 * i / (samples - 1)) for i in range(samples)]
    frames = []
    for t in ts:
        f = _gray_frame(path, t, W, H)
        if f is not None:
            frames.append(f)
    if len(frames) < 3:
        return None

    x0, x1 = int(W * 0.08), int(W * 0.92)
    grads = [np.abs(np.diff(f[:, x0:x1], axis=0)).mean(axis=1) for f in frames]
    med = np.median(np.stack(grads), axis=0)
    lo, hi = int(H * 0.30), int(H * 0.90)
    i = int(np.argmax(med[lo:hi])) + lo
    conf = float(med[i] / (np.median(med[lo:hi]) + 1e-6))
    if conf < 3.0:
        return None
    b = i + 1  # first row of the strongest step
    need = max(2, int(len(frames) * 0.4))
    mL = (int(W * 0.06), int(W * 0.12))
    mR = (int(W * 0.88), int(W * 0.94))

    def bar_below(y2: int) -> int:
        """Frames where a dark, text-carrying bar ends exactly at row y2
        (bright content below it, a step of > 45 grey levels)."""
        n = 0
        for f in frames:
            ar = f[max(y2 - 2, 0): y2 + 1]
            above = np.concatenate([ar[:, mL[0]:mL[1]], ar[:, mR[0]:mR[1]]], axis=1)
            below = f[y2 + 3: y2 + 6, x0:x1]
            if above.size and below.size and above.mean() < 110 and below.mean() - above.mean() > 45:
                n += 1
        return n

    def bar_interior(top: int, bot: int) -> int:
        """Frames where rows top..bot look like a flat dark bar (uniform at
        the left/right margins, which a real picture would not be)."""
        n = 0
        for f in frames:
            rows = np.concatenate([f[top + 3: top + 6], f[max(bot - 3, 0): bot]], axis=0)
            if rows.shape[0] < 4:
                continue
            m = np.concatenate([rows[:, mL[0]:mL[1]], rows[:, mR[0]:mR[1]]], axis=1)
            if m.mean() < 110 and m.std() < 22:
                n += 1
        return n

    # case A: strongest edge = bottom edge of a subtitle bar lying on the
    # lower section (the clip itself ends a few rows above the bar).
    if bar_below(i) >= need:
        a_lo, a_hi = max(i - int(H * 0.05), 0), max(i - int(H * 0.033), 1)
        j = int(np.argmax(med[a_lo:a_hi])) + a_lo
        if bar_interior(j + 1, i) >= need:
            return {"boundary": (j + 1) / H, "bottom": b / H, "has_subtitle": True, "confidence": conf}
    # case B: strongest edge = clip border, a subtitle bar may follow it.
    s_lo, s_hi = b + int(H * 0.025), min(b + int(H * 0.05), H - 8)
    if s_hi > s_lo:
        y2 = int(np.argmax(med[s_lo:s_hi])) + s_lo
        if bar_below(y2) >= need and bar_interior(b, y2) >= need:
            return {"boundary": b / H, "bottom": (y2 + 1) / H, "has_subtitle": True, "confidence": conf}
    return {"boundary": b / H, "bottom": b / H, "has_subtitle": False, "confidence": conf}
