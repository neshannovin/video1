"""Data models shared by the GUI and the processing back-end."""
from __future__ import annotations

from dataclasses import dataclass, field

from .ffmpeg_utils import MediaInfo

# Default cut frames measured on the sample videos (480x854):
#   - without subtitle: the clip ends at row 569  -> 569/854 = 0.666
#   - with subtitle:    the clip ends under the subtitle bar at row 601 -> 0.704
DEFAULT_BOUNDARY = 0.666
DEFAULT_SUB_BOTTOM = 0.704


@dataclass
class VideoItem:
    path: str
    info: MediaInfo
    # cut frame (x, y, w, h) as fractions of the output frame
    rect: list = field(default_factory=lambda: [0.0, 0.0, 1.0, DEFAULT_BOUNDARY])
    keep_sub: bool = False          # keep the original subtitle bar on top of the new clip
    sub_top: float = DEFAULT_BOUNDARY  # where the subtitle bar starts (fraction)
    replacement: str | None = None  # None = automatic / random
    status: str = "آماده"
    progress: float = 0.0
    output: str = ""


@dataclass
class Settings:
    out_dir: str = ""
    width: int = 1080
    height: int = 1920
    fps: int = 30
    crf: int = 20
    preset: str = "medium"
    audio_mode: str = "original"   # original | replacement | mix | none
    mix_volume: float = 0.3
    suffix: str = "_new"
    jobs: int = 2
    random_start: bool = True
    mode: str = "mixed"            # random | selected | mixed
