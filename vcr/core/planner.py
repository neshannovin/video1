"""Decides which replacement clip goes into which video."""
from __future__ import annotations

import random
from dataclasses import dataclass

from .ffmpeg_utils import MediaInfo
from .models import Settings, VideoItem


@dataclass
class Assignment:
    replacement: str
    start: float   # seek offset inside the replacement clip (seconds)
    loop: bool     # replacement is shorter than the video -> loop it


class PlanError(Exception):
    pass


def make_plan(videos: list[VideoItem], pool: dict[str, MediaInfo], settings: Settings,
              rng: random.Random | None = None) -> list[Assignment]:
    """pool: path -> MediaInfo of every replacement clip."""
    rng = rng or random.Random()
    if not pool:
        raise PlanError("هیچ ویدیوی جایگزینی انتخاب نشده است.")
    paths = list(pool.keys())
    bag: list[str] = []

    def next_random() -> str:
        # shuffled "bag": every clip is used once before any is repeated
        nonlocal bag
        if not bag:
            bag = paths[:]
            rng.shuffle(bag)
        return bag.pop()

    plan: list[Assignment] = []
    for v in videos:
        chosen = v.replacement if v.replacement in pool else None
        if settings.mode == "random":
            chosen = None
        elif settings.mode == "selected" and chosen is None:
            chosen = paths[0]
        if chosen is None:
            chosen = next_random()
        rep = pool[chosen]
        loop = rep.duration < v.info.duration - 0.05
        start = 0.0
        if not loop and settings.random_start:
            spare = rep.duration - v.info.duration
            if spare > 0.5:
                start = rng.uniform(0, spare - 0.2)
        plan.append(Assignment(chosen, round(start, 2), loop))
    return plan
