"""Background workers (loading/auto-detection and rendering)."""
from __future__ import annotations

import os
import random
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QThread, Signal

from ..core.detect import detect_layout
from ..core.ffmpeg_utils import probe
from ..core.models import Settings, VideoItem
from ..core.planner import make_plan
from ..core.processor import Cancelled, build_command, run_job, unique_output_path


class LoadWorker(QThread):
    """Probes files and (optionally) auto-detects the cut frame."""
    loaded = Signal(str, object, object)   # path, MediaInfo, layout|None
    failed = Signal(str, str)

    def __init__(self, paths: list[str], detect: bool, parent=None):
        super().__init__(parent)
        self.paths, self.detect = paths, detect

    def run(self):
        for p in self.paths:
            try:
                info = probe(p)
            except Exception as e:  # noqa: BLE001
                self.failed.emit(p, str(e))
                continue
            layout = None
            if self.detect:
                try:
                    layout = detect_layout(p, info)
                except Exception:  # noqa: BLE001
                    layout = None
            self.loaded.emit(p, info, layout)


class DetectWorker(QThread):
    result = Signal(int, object)   # index, layout|None

    def __init__(self, items: list[tuple[int, VideoItem]], parent=None):
        super().__init__(parent)
        self.items = items

    def run(self):
        for idx, v in self.items:
            try:
                self.result.emit(idx, detect_layout(v.path, v.info))
            except Exception:  # noqa: BLE001
                self.result.emit(idx, None)


class RenderWorker(QThread):
    progress = Signal(int, float)
    status = Signal(int, str)
    log = Signal(str)
    finished_all = Signal(int, int)  # ok, failed

    def __init__(self, videos: list[VideoItem], pool: dict, settings: Settings, parent=None):
        super().__init__(parent)
        self.videos, self.pool, self.settings = videos, pool, settings
        self.cancel_ev = threading.Event()
        self.procs: list = []

    def cancel(self):
        self.cancel_ev.set()
        for p in list(self.procs):
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass

    def run(self):
        st = self.settings
        try:
            os.makedirs(st.out_dir, exist_ok=True)
            plan = make_plan(self.videos, self.pool, st, random.Random())
        except Exception as e:  # noqa: BLE001
            self.log.emit(f"خطا: {e}")
            self.finished_all.emit(0, len(self.videos))
            return

        ok = fail = 0
        lock = threading.Lock()
        # reserve unique output names up-front so parallel jobs never collide
        outs = []
        reserved: set[str] = set()
        for v in self.videos:
            stem = os.path.splitext(os.path.basename(v.path))[0]
            path = unique_output_path(st.out_dir, stem, st.suffix)
            n = 2
            while path in reserved:
                path = unique_output_path(st.out_dir, f"{stem}_{n}", st.suffix)
                n += 1
            reserved.add(path)
            outs.append(path)

        def job(i: int):
            nonlocal ok, fail
            v, asg = self.videos[i], plan[i]
            if self.cancel_ev.is_set():
                self.status.emit(i, "لغو شد")
                return
            self.status.emit(i, "در حال پردازش…")
            rep_info = self.pool[asg.replacement]
            try:
                cmd = build_command(v, asg, st, rep_info.has_audio, outs[i])
                self.log.emit(f"▶ {os.path.basename(v.path)}  ←  {os.path.basename(asg.replacement)}"
                              f"{' (حلقه)' if asg.loop else ''}")
                run_job(cmd, v.info.duration, lambda f, i=i: self.progress.emit(i, f), self.cancel_ev, self.procs)
                v.output = outs[i]
                self.progress.emit(i, 1.0)
                self.status.emit(i, "انجام شد")
                self.log.emit(f"✔ ذخیره شد: {outs[i]}")
                with lock:
                    ok += 1
            except Cancelled:
                self.status.emit(i, "لغو شد")
                try:
                    if os.path.exists(outs[i]):
                        os.remove(outs[i])
                except OSError:
                    pass
            except Exception as e:  # noqa: BLE001
                self.status.emit(i, "خطا")
                self.log.emit(f"✘ {os.path.basename(v.path)}: {e}")
                with lock:
                    fail += 1

        with ThreadPoolExecutor(max_workers=max(1, st.jobs)) as ex:
            list(ex.map(job, range(len(self.videos))))
        self.finished_all.emit(ok, fail)
