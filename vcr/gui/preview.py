"""Interactive preview: shows a frame and lets the user drag the cut frame."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

TOL = 9  # pixels


class PreviewWidget(QWidget):
    changed = Signal()  # the user edited the frame / subtitle line

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 460)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.frame: QImage | None = None
        self.overlay: QImage | None = None
        self.cut = [0.0, 0.0, 1.0, 0.666]
        self.keep_sub = False
        self.sub_top = 0.666
        self.show_result = True
        self._drag = None

    # ---- data -------------------------------------------------------
    def set_frame(self, img: QImage | None):
        self.frame = img
        self.update()

    def set_overlay(self, img: QImage | None):
        self.overlay = img
        self.update()

    def set_state(self, rect, keep_sub, sub_top):
        self.cut = list(rect)
        self.keep_sub = bool(keep_sub)
        self.sub_top = float(sub_top)
        self.update()

    # ---- geometry ---------------------------------------------------
    def _area(self) -> QRectF:
        m = 8
        avail = QRectF(m, m, max(self.width() - 2 * m, 10), max(self.height() - 2 * m, 10))
        if not self.frame or self.frame.isNull():
            return avail
        ar = self.frame.width() / self.frame.height()
        w, h = avail.width(), avail.height()
        if w / h > ar:
            w = h * ar
        else:
            h = w / ar
        return QRectF(avail.x() + (avail.width() - w) / 2, avail.y() + (avail.height() - h) / 2, w, h)

    def _rect_px(self) -> QRectF:
        a = self._area()
        x, y, w, h = self.cut
        return QRectF(a.x() + x * a.width(), a.y() + y * a.height(), w * a.width(), h * a.height())

    def _sub_y(self) -> float:
        a = self._area()
        return a.y() + self.sub_top * a.height()

    # ---- painting ---------------------------------------------------
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(30, 30, 34))
        a = self._area()
        if not self.frame or self.frame.isNull():
            p.setPen(QColor(200, 200, 200))
            p.drawText(self.rect(), Qt.AlignCenter, "ویدیویی انتخاب نشده است")
            return
        p.drawImage(a, self.frame)
        r = self._rect_px()
        if self.show_result and self.overlay is not None and not self.overlay.isNull():
            p.save()
            p.setClipRect(r)
            s = max(r.width() / self.overlay.width(), r.height() / self.overlay.height())
            tw, th = self.overlay.width() * s, self.overlay.height() * s
            p.drawImage(QRectF(r.x() + (r.width() - tw) / 2, r.y() + (r.height() - th) / 2, tw, th), self.overlay)
            p.restore()
            if self.keep_sub:
                top = self._sub_y()
                bot = r.bottom()
                if bot > top:
                    src = QRectF(0, self.sub_top * self.frame.height(), self.frame.width(),
                                 (bot - top) / a.height() * self.frame.height())
                    p.drawImage(QRectF(a.x(), top, a.width(), bot - top), self.frame, src)
        else:
            p.fillRect(r, QColor(255, 60, 60, 60))
        p.setPen(QPen(QColor(255, 70, 70), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        p.setBrush(QBrush(QColor(255, 255, 255)))
        p.setPen(QPen(QColor(255, 70, 70), 1))
        for pt in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight(),
                   QPointF(r.center().x(), r.top()), QPointF(r.center().x(), r.bottom()),
                   QPointF(r.left(), r.center().y()), QPointF(r.right(), r.center().y())):
            p.drawRect(QRectF(pt.x() - 4, pt.y() - 4, 8, 8))
        if self.keep_sub:
            pen = QPen(QColor(60, 200, 255), 2, Qt.DashLine)
            p.setPen(pen)
            y = self._sub_y()
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y))

    # ---- mouse ------------------------------------------------------
    def _hit(self, pos: QPointF):
        r = self._rect_px()
        if self.keep_sub and abs(pos.y() - self._sub_y()) <= TOL and r.left() - 20 <= pos.x() <= r.right() + 20:
            return ("sub",)
        near_l = abs(pos.x() - r.left()) <= TOL
        near_r = abs(pos.x() - r.right()) <= TOL
        near_t = abs(pos.y() - r.top()) <= TOL
        near_b = abs(pos.y() - r.bottom()) <= TOL
        inside_x = r.left() - TOL <= pos.x() <= r.right() + TOL
        inside_y = r.top() - TOL <= pos.y() <= r.bottom() + TOL
        edges = set()
        if near_l and inside_y:
            edges.add("l")
        if near_r and inside_y:
            edges.add("r")
        if near_t and inside_x:
            edges.add("t")
        if near_b and inside_x:
            edges.add("b")
        if edges:
            return ("edge", edges)
        if r.contains(pos):
            return ("move",)
        return None

    def _cursor_for(self, hit):
        if hit is None:
            return Qt.ArrowCursor
        if hit[0] == "sub":
            return Qt.SizeVerCursor
        if hit[0] == "move":
            return Qt.SizeAllCursor
        e = hit[1]
        if ("l" in e or "r" in e) and ("t" in e or "b" in e):
            return Qt.SizeFDiagCursor if (("l" in e) == ("t" in e)) else Qt.SizeBDiagCursor
        return Qt.SizeHorCursor if ("l" in e or "r" in e) else Qt.SizeVerCursor

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton or not self.frame:
            return
        hit = self._hit(ev.position())
        if hit:
            self._drag = (hit, ev.position(), list(self.cut), self.sub_top)

    def mouseMoveEvent(self, ev):
        if not self._drag:
            self.setCursor(QCursor(self._cursor_for(self._hit(ev.position()))))
            return
        hit, start, rect0, sub0 = self._drag
        a = self._area()
        dx = (ev.position().x() - start.x()) / a.width()
        dy = (ev.position().y() - start.y()) / a.height()
        x, y, w, h = rect0
        mn = 0.02
        if hit[0] == "sub":
            self.sub_top = min(max(sub0 + dy, 0.0), 1.0)
        elif hit[0] == "move":
            x = min(max(x + dx, 0.0), 1.0 - w)
            y = min(max(y + dy, 0.0), 1.0 - h)
        else:
            e = hit[1]
            l, t, r, b = x, y, x + w, y + h
            if "l" in e:
                l = min(max(l + dx, 0.0), r - mn)
            if "r" in e:
                r = max(min(r + dx, 1.0), l + mn)
            if "t" in e:
                t = min(max(t + dy, 0.0), b - mn)
            if "b" in e:
                b = max(min(b + dy, 1.0), t + mn)
            x, y, w, h = l, t, r - l, b - t
        self.cut = [x, y, w, h]
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, _ev):
        self._drag = None
