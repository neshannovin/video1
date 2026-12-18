"""Main window of the application (Persian / RTL)."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QGridLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core.ffmpeg_utils import MediaInfo, grab_frame_png, probe
from ..core.models import DEFAULT_BOUNDARY, DEFAULT_SUB_BOTTOM, Settings, VideoItem
from .preview import PreviewWidget
from .workers import DetectWorker, LoadWorker, RenderWorker

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".ts")
FILTER = "ویدیو (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.flv *.wmv *.ts);;همه فایل‌ها (*.*)"


def fmt_time(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("جایگزین‌کننده‌ی گروهی بخش بالای ویدیو")
        self.resize(1400, 860)
        self.setAcceptDrops(True)
        self.videos: list[VideoItem] = []
        self.pool: dict[str, MediaInfo] = {}
        self.cur = -1
        self._loading = False
        self._frame_cache: dict = {}
        self._workers: list = []
        self.render_worker: RenderWorker | None = None
        self.qs = QSettings("VideoReplacer", "VideoReplacer")

        self._build_ui()
        self.out_edit.setText(self.qs.value("out_dir", "", str))
        self.frame_timer = QTimer(self, singleShot=True, interval=150)
        self.frame_timer.timeout.connect(self._refresh_frame)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        split = QSplitter(Qt.Horizontal)
        self.setCentralWidget(split)

        # ---------- left: lists
        left = QWidget()
        lv = QVBoxLayout(left)

        gb = QGroupBox("۱) ویدیوهای اصلی (هر تعداد)")
        gl = QVBoxLayout(gb)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["نام فایل", "مدت", "اندازه", "کادر کات", "ویدیوی جایگزین", "وضعیت"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in ((1, 50), (2, 80), (3, 130), (4, 150), (5, 110)):
            hh.setSectionResizeMode(c, QHeaderView.Interactive)
            self.table.setColumnWidth(c, w)
        self.table.itemSelectionChanged.connect(self._on_select)
        gl.addWidget(self.table)
        row = QHBoxLayout()
        for text, fn in (("افزودن ویدیو…", self._add_videos), ("افزودن پوشه…", self._add_folder),
                         ("حذف انتخاب‌شده", self._remove_video), ("پاک کردن همه", self._clear_videos)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        gl.addLayout(row)
        self.auto_detect = QCheckBox("تشخیص خودکار کادر هنگام افزودن ویدیو")
        self.auto_detect.setChecked(True)
        gl.addWidget(self.auto_detect)
        lv.addWidget(gb, 3)

        gb2 = QGroupBox("۲) ویدیوهای جایگزین (برای قرار گرفتن در کادر)")
        g2 = QVBoxLayout(gb2)
        self.pool_list = QListWidget()
        self.pool_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        g2.addWidget(self.pool_list)
        row = QHBoxLayout()
        for text, fn in (("افزودن…", self._add_pool), ("افزودن پوشه…", self._add_pool_folder),
                         ("حذف", self._remove_pool), ("پاک کردن", self._clear_pool)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        g2.addLayout(row)
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("روش انتخاب:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("تصادفی (هر کلیپ یک‌بار تا تمام شدن فهرست)", "random")
        self.mode_combo.addItem("انتخابی (طبق ستون «ویدیوی جایگزین»)", "selected")
        self.mode_combo.addItem("ترکیبی (انتخابی‌ها ثابت، بقیه تصادفی)", "mixed")
        self.mode_combo.setCurrentIndex(2)
        mrow.addWidget(self.mode_combo, 1)
        g2.addLayout(mrow)
        b = QPushButton("اختصاص کلیپِ انتخاب‌شده در فهرست به «همه‌ی ویدیوها»")
        b.clicked.connect(self._assign_selected_to_all)
        g2.addWidget(b)
        self.rand_start = QCheckBox("شروع تصادفی از داخل کلیپ جایگزین (اگر بلندتر از ویدیو باشد)")
        self.rand_start.setChecked(True)
        g2.addWidget(self.rand_start)
        lv.addWidget(gb2, 2)
        split.addWidget(left)

        # ---------- right: preview + settings
        right = QWidget()
        rv = QHBoxLayout(right)

        pv = QVBoxLayout()
        self.preview = PreviewWidget()
        self.preview.changed.connect(self._on_preview_changed)
        pv.addWidget(self.preview, 1)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(300)
        self.slider.valueChanged.connect(lambda _v: self.frame_timer.start())
        pv.addWidget(self.slider)
        self.show_result = QCheckBox("نمایش ویدیوی جایگزین داخل کادر")
        self.show_result.setChecked(True)
        self.show_result.toggled.connect(self._on_show_result)
        pv.addWidget(self.show_result)
        rv.addLayout(pv, 3)

        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0)

        gb3 = QGroupBox("۳) کادر کات (با موس روی پیش‌نمایش هم قابل کشیدن است)")
        g3 = QGridLayout(gb3)
        self.sync = QCheckBox("اعمال همزمان تغییرات روی همه‌ی ویدیوها")
        self.sync.setChecked(True)
        g3.addWidget(self.sync, 0, 0, 1, 4)
        self.sp = {}
        for i, (key, label) in enumerate((("x", "چپ %"), ("y", "بالا %"), ("w", "عرض %"), ("h", "ارتفاع %"))):
            sp = QDoubleSpinBox()
            sp.setRange(0, 100)
            sp.setDecimals(1)
            sp.setSingleStep(0.5)
            sp.valueChanged.connect(self._on_spin_changed)
            self.sp[key] = sp
            g3.addWidget(QLabel(label), 1 + i // 2, (i % 2) * 2)
            g3.addWidget(sp, 1 + i // 2, (i % 2) * 2 + 1)
        self.keep_sub = QCheckBox("حفظ زیرنویس اصلی روی ویدیوی جدید")
        self.keep_sub.toggled.connect(self._on_spin_changed)
        g3.addWidget(self.keep_sub, 3, 0, 1, 2)
        self.sub_top = QDoubleSpinBox()
        self.sub_top.setRange(0, 100)
        self.sub_top.setDecimals(1)
        self.sub_top.valueChanged.connect(self._on_spin_changed)
        g3.addWidget(QLabel("شروع زیرنویس %"), 3, 2)
        g3.addWidget(self.sub_top, 3, 3)
        b1 = QPushButton(f"پیش‌فرض: بدون زیرنویس (برش در {DEFAULT_BOUNDARY * 100:.1f}٪)")
        b1.clicked.connect(lambda: self._apply_preset(False))
        b2 = QPushButton(f"پیش‌فرض: برش از زیر زیرنویس ({DEFAULT_SUB_BOTTOM * 100:.1f}٪)")
        b2.clicked.connect(lambda: self._apply_preset(True))
        b3 = QPushButton("تشخیص خودکار کادر برای همه")
        b3.clicked.connect(self._detect_all)
        b4 = QPushButton("اعمال کادر این ویدیو روی همه")
        b4.clicked.connect(self._copy_to_all)
        g3.addWidget(b1, 4, 0, 1, 4)
        g3.addWidget(b2, 5, 0, 1, 4)
        g3.addWidget(b3, 6, 0, 1, 2)
        g3.addWidget(b4, 6, 2, 1, 2)
        sv.addWidget(gb3)

        gb4 = QGroupBox("۴) خروجی (برای همه‌ی ویدیوها یکسان)")
        g4 = QGridLayout(gb4)
        g4.addWidget(QLabel("پوشه‌ی ذخیره:"), 0, 0)
        self.out_edit = QLineEdit()
        g4.addWidget(self.out_edit, 0, 1, 1, 2)
        bb = QPushButton("انتخاب…")
        bb.clicked.connect(self._pick_out)
        g4.addWidget(bb, 0, 3)
        g4.addWidget(QLabel("اندازه:"), 1, 0)
        self.size_combo = QComboBox()
        for text, wh in (("1080 × 1920 (عمودی)", (1080, 1920)), ("720 × 1280 (عمودی)", (720, 1280)),
                         ("1080 × 1080 (مربع)", (1080, 1080)), ("1920 × 1080 (افقی)", (1920, 1080)),
                         ("دلخواه", None)):
            self.size_combo.addItem(text, wh)
        self.size_combo.currentIndexChanged.connect(self._on_size_combo)
        g4.addWidget(self.size_combo, 1, 1)
        self.w_spin = QSpinBox()
        self.w_spin.setRange(64, 7680)
        self.w_spin.setValue(1080)
        self.h_spin = QSpinBox()
        self.h_spin.setRange(64, 7680)
        self.h_spin.setValue(1920)
        g4.addWidget(self.w_spin, 1, 2)
        g4.addWidget(self.h_spin, 1, 3)
        self.w_spin.setEnabled(False)
        self.h_spin.setEnabled(False)
        g4.addWidget(QLabel("فریم‌ریت:"), 2, 0)
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(10, 120)
        self.fps_spin.setValue(30)
        g4.addWidget(self.fps_spin, 2, 1)
        g4.addWidget(QLabel("کیفیت (CRF؛ کمتر = بهتر):"), 2, 2)
        self.crf_spin = QSpinBox()
        self.crf_spin.setRange(14, 35)
        self.crf_spin.setValue(20)
        g4.addWidget(self.crf_spin, 2, 3)
        g4.addWidget(QLabel("صدا:"), 3, 0)
        self.audio_combo = QComboBox()
        self.audio_combo.addItem("صدای ویدیوی اصلی", "original")
        self.audio_combo.addItem("صدای ویدیوی جایگزین", "replacement")
        self.audio_combo.addItem("ترکیب هر دو", "mix")
        self.audio_combo.addItem("بدون صدا", "none")
        g4.addWidget(self.audio_combo, 3, 1)
        g4.addWidget(QLabel("پسوند نام فایل:"), 3, 2)
        self.suffix_edit = QLineEdit("_new")
        g4.addWidget(self.suffix_edit, 3, 3)
        g4.addWidget(QLabel("سرعت انکود:"), 4, 0)
        self.preset_combo = QComboBox()
        for p in ("ultrafast", "veryfast", "faster", "fast", "medium", "slow"):
            self.preset_combo.addItem(p, p)
        self.preset_combo.setCurrentText("medium")
        g4.addWidget(self.preset_combo, 4, 1)
        g4.addWidget(QLabel("تعداد پردازش همزمان:"), 4, 2)
        self.jobs_spin = QSpinBox()
        self.jobs_spin.setRange(1, max(2, (os.cpu_count() or 4)))
        self.jobs_spin.setValue(min(2, self.jobs_spin.maximum()))
        g4.addWidget(self.jobs_spin, 4, 3)
        sv.addWidget(gb4)

        row = QHBoxLayout()
        self.start_btn = QPushButton("شروع پردازش همه‌ی ویدیوها")
        self.start_btn.setMinimumHeight(40)
        self.start_btn.setStyleSheet("font-weight:bold;")
        self.start_btn.clicked.connect(self._start)
        self.stop_btn = QPushButton("توقف")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        row.addWidget(self.start_btn, 3)
        row.addWidget(self.stop_btn, 1)
        sv.addLayout(row)
        self.total_bar = QProgressBar()
        sv.addWidget(self.total_bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        sv.addWidget(self.log, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(side)
        scroll.setMinimumWidth(430)
        rv.addWidget(scroll, 2)

        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)

    # ------------------------------------------------------------ helpers
    def _log(self, text: str):
        self.log.appendPlainText(text)

    def _cut_text(self, v: VideoItem) -> str:
        x, y, w, h = v.rect
        s = f"{y * 100:.1f}→{(y + h) * 100:.1f}٪"
        if v.keep_sub:
            s += " +زیرنویس"
        return s

    def _status_bar(self, row: int) -> QProgressBar | None:
        w = self.table.cellWidget(row, 5)
        return w if isinstance(w, QProgressBar) else None

    def _add_row(self, v: VideoItem):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(os.path.basename(v.path)))
        self.table.item(r, 0).setToolTip(v.path)
        self.table.setItem(r, 1, QTableWidgetItem(fmt_time(v.info.duration)))
        self.table.setItem(r, 2, QTableWidgetItem(f"{v.info.width}×{v.info.height}"))
        self.table.setItem(r, 3, QTableWidgetItem(self._cut_text(v)))
        combo = QComboBox()
        combo.currentIndexChanged.connect(lambda _i, c=combo: self._on_row_combo(c))
        self.table.setCellWidget(r, 4, combo)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setFormat("آماده")
        self.table.setCellWidget(r, 5, bar)
        self._fill_combo(combo, v)

    def _fill_combo(self, combo: QComboBox, v: VideoItem):
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("خودکار", None)
        for p in self.pool:
            combo.addItem(os.path.basename(p), p)
        idx = combo.findData(v.replacement) if v.replacement else 0
        combo.setCurrentIndex(max(idx, 0))
        if idx < 0:
            v.replacement = None
        combo.blockSignals(False)

    def _refresh_combos(self):
        for r, v in enumerate(self.videos):
            w = self.table.cellWidget(r, 4)
            if isinstance(w, QComboBox):
                self._fill_combo(w, v)

    def _on_row_combo(self, combo: QComboBox):
        for r in range(self.table.rowCount()):
            if self.table.cellWidget(r, 4) is combo:
                self.videos[r].replacement = combo.currentData()
                if r == self.cur:
                    self._refresh_overlay()
                return

    def _refresh_row_cut(self, r: int):
        it = self.table.item(r, 3)
        if it:
            it.setText(self._cut_text(self.videos[r]))

    # --------------------------------------------------------- add / remove
    def _collect_videos_in(self, folder: str) -> list[str]:
        out = []
        for root, _d, files in os.walk(folder):
            for f in sorted(files):
                if f.lower().endswith(VIDEO_EXT):
                    out.append(os.path.join(root, f))
        return out

    def _add_videos(self):
        files, _ = QFileDialog.getOpenFileNames(self, "انتخاب ویدیوهای اصلی", "", FILTER)
        if files:
            self._load_videos(files)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "انتخاب پوشه")
        if d:
            self._load_videos(self._collect_videos_in(d))

    def _load_videos(self, paths: list[str]):
        known = {v.path for v in self.videos}
        paths = [p for p in paths if p not in known]
        if not paths:
            return
        self._log(f"در حال خواندن {len(paths)} ویدیو…")
        w = LoadWorker(paths, self.auto_detect.isChecked(), self)
        w.loaded.connect(self._on_loaded)
        w.failed.connect(lambda p, e: self._log(f"✘ {os.path.basename(p)}: {e}"))
        w.finished.connect(lambda w=w: self._workers.remove(w) if w in self._workers else None)
        self._workers.append(w)
        w.start()

    def _apply_layout(self, v: VideoItem, lay: dict | None):
        if not lay:
            return
        top, bottom = lay["boundary"], lay["bottom"]
        if lay["has_subtitle"]:
            v.rect = [0.0, 0.0, 1.0, bottom]
            v.keep_sub, v.sub_top = True, top
        else:
            v.rect = [0.0, 0.0, 1.0, top]
            v.keep_sub, v.sub_top = False, top

    def _on_loaded(self, path: str, info: MediaInfo, lay):
        v = VideoItem(path, info)
        # new videos start from the current frame when "sync" is on (so every
        # video shares one frame), unless auto-detection found their own.
        if lay:
            self._apply_layout(v, lay)
        elif self.videos and self.sync.isChecked():
            ref = self.videos[max(self.cur, 0)]
            v.rect, v.keep_sub, v.sub_top = list(ref.rect), ref.keep_sub, ref.sub_top
        self.videos.append(v)
        self._add_row(v)
        if self.cur < 0:
            self.table.selectRow(0)

    def _remove_video(self):
        r = self.table.currentRow()
        if r < 0:
            return
        self.table.removeRow(r)
        del self.videos[r]
        self.cur = -1
        if self.videos:
            self.table.selectRow(min(r, len(self.videos) - 1))
        else:
            self.preview.set_frame(None)

    def _clear_videos(self):
        self.table.setRowCount(0)
        self.videos.clear()
        self.cur = -1
        self.preview.set_frame(None)
        self.preview.set_overlay(None)

    # ------------------------------------------------------------- pool
    def _add_pool_paths(self, paths: list[str]):
        for p in paths:
            if p in self.pool:
                continue
            try:
                self.pool[p] = probe(p)
            except Exception as e:  # noqa: BLE001
                self._log(f"✘ {os.path.basename(p)}: {e}")
                continue
            it = QListWidgetItem(f"{os.path.basename(p)}   ({fmt_time(self.pool[p].duration)})")
            it.setData(Qt.UserRole, p)
            it.setToolTip(p)
            self.pool_list.addItem(it)
        self._refresh_combos()
        self._refresh_overlay()

    def _add_pool(self):
        files, _ = QFileDialog.getOpenFileNames(self, "انتخاب ویدیوهای جایگزین", "", FILTER)
        self._add_pool_paths(files)

    def _add_pool_folder(self):
        d = QFileDialog.getExistingDirectory(self, "انتخاب پوشه")
        if d:
            self._add_pool_paths(self._collect_videos_in(d))

    def _remove_pool(self):
        for it in self.pool_list.selectedItems():
            self.pool.pop(it.data(Qt.UserRole), None)
            self.pool_list.takeItem(self.pool_list.row(it))
        self._refresh_combos()
        self._refresh_overlay()

    def _clear_pool(self):
        self.pool.clear()
        self.pool_list.clear()
        self._refresh_combos()
        self._refresh_overlay()

    def _assign_selected_to_all(self):
        items = self.pool_list.selectedItems()
        if not items:
            QMessageBox.information(self, "توجه", "ابتدا یک کلیپ را در فهرست جایگزین‌ها انتخاب کنید.")
            return
        p = items[0].data(Qt.UserRole)
        for v in self.videos:
            v.replacement = p
        self._refresh_combos()
        self._refresh_overlay()

    # ----------------------------------------------------- selection/preview
    def _on_select(self):
        r = self.table.currentRow()
        if r < 0 or r >= len(self.videos):
            return
        self.cur = r
        self._push_to_controls()
        self._refresh_frame()

    def _push_to_controls(self):
        v = self.videos[self.cur]
        self._loading = True
        for key, val in zip("xywh", v.rect):
            self.sp[key].setValue(val * 100)
        self.keep_sub.setChecked(v.keep_sub)
        self.sub_top.setValue(v.sub_top * 100)
        self.sub_top.setEnabled(v.keep_sub)
        self._loading = False
        self.preview.set_state(v.rect, v.keep_sub, v.sub_top)

    def _frame_image(self, path: str, t: float, max_w: int = 720) -> QImage | None:
        key = (path, round(t, 1))
        if key in self._frame_cache:
            return self._frame_cache[key]
        data = grab_frame_png(path, t, max_w)
        img = QImage.fromData(data) if data else None
        if img is not None and not img.isNull():
            if len(self._frame_cache) > 80:
                self._frame_cache.clear()
            self._frame_cache[key] = img
            return img
        return None

    def _refresh_frame(self):
        if self.cur < 0 or self.cur >= len(self.videos):
            return
        v = self.videos[self.cur]
        t = v.info.duration * self.slider.value() / 1000.0
        self.preview.set_frame(self._frame_image(v.path, min(t, max(v.info.duration - 0.2, 0))))
        self._refresh_overlay()

    def _current_replacement(self) -> str | None:
        if self.cur < 0 or not self.pool:
            return None
        v = self.videos[self.cur]
        if v.replacement in self.pool:
            return v.replacement
        sel = self.pool_list.selectedItems()
        if sel:
            return sel[0].data(Qt.UserRole)
        return next(iter(self.pool))

    def _refresh_overlay(self):
        p = self._current_replacement()
        if not p or not self.show_result.isChecked():
            self.preview.set_overlay(None)
            return
        self.preview.set_overlay(self._frame_image(p, min(1.0, self.pool[p].duration / 2), 540))

    def _on_show_result(self, on: bool):
        self.preview.show_result = on
        self._refresh_overlay()
        self.preview.update()

    # -------------------------------------------------------- frame editing
    def _apply_to_targets(self, rect, keep_sub, sub_top, force_all: bool = False):
        targets = range(len(self.videos)) if (self.sync.isChecked() or force_all) else [self.cur]
        for i in targets:
            if 0 <= i < len(self.videos):
                v = self.videos[i]
                v.rect, v.keep_sub, v.sub_top = list(rect), keep_sub, sub_top
                self._refresh_row_cut(i)

    def _on_preview_changed(self):
        if self.cur < 0:
            return
        pv = self.preview
        self._apply_to_targets(pv.cut, pv.keep_sub, pv.sub_top)
        self._push_to_controls_keep_preview()

    def _push_to_controls_keep_preview(self):
        v = self.videos[self.cur]
        self._loading = True
        for key, val in zip("xywh", v.rect):
            self.sp[key].setValue(val * 100)
        self.sub_top.setValue(v.sub_top * 100)
        self._loading = False

    def _on_spin_changed(self, *_a):
        if self._loading or self.cur < 0:
            return
        rect = [self.sp[k].value() / 100.0 for k in "xywh"]
        rect[2] = min(rect[2], 1.0 - rect[0]) if rect[0] < 1 else rect[2]
        rect[3] = min(rect[3], 1.0 - rect[1]) if rect[1] < 1 else rect[3]
        rect[2], rect[3] = max(rect[2], 0.01), max(rect[3], 0.01)
        keep = self.keep_sub.isChecked()
        self.sub_top.setEnabled(keep)
        self._apply_to_targets(rect, keep, self.sub_top.value() / 100.0)
        v = self.videos[self.cur]
        self.preview.set_state(v.rect, v.keep_sub, v.sub_top)

    def _apply_preset(self, with_sub: bool):
        if self.cur < 0:
            return
        if with_sub:
            rect, keep, st = [0.0, 0.0, 1.0, DEFAULT_SUB_BOTTOM], True, DEFAULT_BOUNDARY
        else:
            rect, keep, st = [0.0, 0.0, 1.0, DEFAULT_BOUNDARY], False, DEFAULT_BOUNDARY
        self._apply_to_targets(rect, keep, st)
        self._push_to_controls()

    def _copy_to_all(self):
        if self.cur < 0:
            return
        v = self.videos[self.cur]
        self._apply_to_targets(v.rect, v.keep_sub, v.sub_top, force_all=True)

    def _detect_all(self):
        if not self.videos:
            return
        self._log("در حال تشخیص خودکار کادر…")
        w = DetectWorker(list(enumerate(self.videos)), self)
        w.result.connect(self._on_detected)
        w.finished.connect(lambda w=w: (self._workers.remove(w) if w in self._workers else None,
                                        self._log("تشخیص خودکار تمام شد.")))
        self._workers.append(w)
        w.start()

    def _on_detected(self, idx: int, lay):
        if idx >= len(self.videos):
            return
        if not lay:
            self._log(f"؟ {os.path.basename(self.videos[idx].path)}: مرز مطمئنی پیدا نشد (کادر قبلی حفظ شد)")
            return
        self._apply_layout(self.videos[idx], lay)
        self._refresh_row_cut(idx)
        if idx == self.cur:
            self._push_to_controls()

    # ---------------------------------------------------------------- output
    def _pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "پوشه‌ی ذخیره‌ی خروجی", self.out_edit.text())
        if d:
            self.out_edit.setText(d)
            self.qs.setValue("out_dir", d)

    def _on_size_combo(self):
        wh = self.size_combo.currentData()
        custom = wh is None
        self.w_spin.setEnabled(custom)
        self.h_spin.setEnabled(custom)
        if wh:
            self.w_spin.setValue(wh[0])
            self.h_spin.setValue(wh[1])

    def _settings(self) -> Settings:
        return Settings(
            out_dir=self.out_edit.text().strip(), width=self.w_spin.value(), height=self.h_spin.value(),
            fps=self.fps_spin.value(), crf=self.crf_spin.value(), preset=self.preset_combo.currentData(),
            audio_mode=self.audio_combo.currentData(), suffix=self.suffix_edit.text(),
            jobs=self.jobs_spin.value(), random_start=self.rand_start.isChecked(),
            mode=self.mode_combo.currentData(),
        )

    def _start(self):
        st = self._settings()
        if not self.videos:
            QMessageBox.warning(self, "توجه", "ابتدا ویدیوهای اصلی را اضافه کنید.")
            return
        if not self.pool:
            QMessageBox.warning(self, "توجه", "ابتدا ویدیوهای جایگزین را اضافه کنید.")
            return
        if not st.out_dir:
            QMessageBox.warning(self, "توجه", "پوشه‌ی ذخیره‌ی خروجی را انتخاب کنید.")
            return
        self.qs.setValue("out_dir", st.out_dir)
        for r, v in enumerate(self.videos):
            v.progress = 0
            b = self._status_bar(r)
            if b:
                b.setValue(0)
                b.setFormat("در صف")
        self.total_bar.setValue(0)
        self._progress = [0.0] * len(self.videos)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        w = RenderWorker(self.videos, dict(self.pool), st, self)
        w.progress.connect(self._on_progress)
        w.status.connect(self._on_status)
        w.log.connect(self._log)
        w.finished_all.connect(self._on_done)
        self.render_worker = w
        w.start()

    def _stop(self):
        if self.render_worker:
            self.render_worker.cancel()
            self._log("در حال توقف…")

    def _on_progress(self, i: int, f: float):
        self._progress[i] = f
        b = self._status_bar(i)
        if b:
            b.setValue(int(f * 100))
            b.setFormat(f"{int(f * 100)}٪")
        self.total_bar.setValue(int(sum(self._progress) / len(self._progress) * 100))

    def _on_status(self, i: int, text: str):
        b = self._status_bar(i)
        if b and text != "در حال پردازش…":
            b.setFormat(text)

    def _on_done(self, ok: int, fail: int):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self._log(f"پایان: {ok} موفق، {fail} ناموفق.")
        QMessageBox.information(self, "پایان", f"{ok} ویدیو ذخیره شد." + (f"\n{fail} مورد با خطا مواجه شد." if fail else ""))

    # --------------------------------------------------------- drag & drop
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        paths = []
        for u in ev.mimeData().urls():
            p = u.toLocalFile()
            if os.path.isdir(p):
                paths += self._collect_videos_in(p)
            elif p.lower().endswith(VIDEO_EXT):
                paths.append(p)
        self._load_videos(paths)

    def closeEvent(self, ev):
        if self.render_worker and self.render_worker.isRunning():
            self.render_worker.cancel()
            self.render_worker.wait(3000)
        super().closeEvent(ev)
