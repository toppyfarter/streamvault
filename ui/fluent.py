from __future__ import annotations

import ctypes
import math
import re
import sys
from typing import Literal

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

ThemeMode = Literal["dark", "light"]

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#202020",
        "nav_bg": "#202020",
        "content_bg": "#272727",
        "card": "#2D2D2D",
        "card_hover": "#333333",
        "card_alt": "#323232",
        "input_bg": "#242424",
        "border": "#383838",
        "border_strong": "#484848",
        "border_highlight": "#4F4F4F",
        "divider": "#363636",
        "text": "#FFFFFF",
        "text_sec": "#CFCFCF",
        "text_muted": "#9A9A9A",
        "accent": "#60CDFF",
        "accent_hover": "#52BFEF",
        "accent_pressed": "#42AEDB",
        "accent_text": "#000000",
        "accent_subtle": "#1E3542",
        "btn_bg": "#363636",
        "btn_hover": "#404040",
        "btn_pressed": "#2E2E2E",
        "btn_border": "#464646",
        "danger": "#FF99A4",
        "danger_solid": "#E85564",
        "danger_bg": "#442726",
        "success": "#6CCB5F",
        "success_bg": "#253B24",
        "warning": "#FCE100",
        "warning_bg": "#433519",
        "info_bg": "#253340",
        "nav_hover": "#2C2C2C",
        "nav_active": "#333333",
        "seg_bg": "#222222",
        "seg_pill": "#383838",
        "scroll_thumb": "#555555",
    },
    "light": {
        "bg": "#F3F3F3",
        "nav_bg": "#F3F3F3",
        "content_bg": "#F9F9F9",
        "card": "#FFFFFF",
        "card_hover": "#F6F6F6",
        "card_alt": "#F5F5F5",
        "input_bg": "#FFFFFF",
        "border": "#E5E5E5",
        "border_strong": "#CFCFCF",
        "border_highlight": "#FFFFFF",
        "divider": "#EAEAEA",
        "text": "#1A1A1A",
        "text_sec": "#5D5D5D",
        "text_muted": "#858585",
        "accent": "#0067C0",
        "accent_hover": "#005FB8",
        "accent_pressed": "#0053A0",
        "accent_text": "#FFFFFF",
        "accent_subtle": "#EBF3FC",
        "btn_bg": "#FBFBFB",
        "btn_hover": "#F3F3F3",
        "btn_pressed": "#EAEAEA",
        "btn_border": "#DCDCDC",
        "danger": "#C42B1C",
        "danger_solid": "#C42B1C",
        "danger_bg": "#FDE7E9",
        "success": "#0F7B0F",
        "success_bg": "#DFF6DD",
        "warning": "#9D5D00",
        "warning_bg": "#FFF4CE",
        "info_bg": "#EBF3FC",
        "nav_hover": "#EAEAEA",
        "nav_active": "#E4E4E4",
        "seg_bg": "#EDEDED",
        "seg_pill": "#FFFFFF",
        "scroll_thumb": "#BDBDBD",
    },
}


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(c1.red() + (c2.red() - c1.red()) * t),
        int(c1.green() + (c2.green() - c1.green()) * t),
        int(c1.blue() + (c2.blue() - c1.blue()) * t),
        int(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
    )


# Official Lucide icon (24x24 viewBox) selected from github.com/lucide-icons/lucide
APP_ICON_NAME = "hard-drive-download"

# Exact SVG primitives sourced from github.com/lucide-icons/lucide (icons/*.svg)
LUCIDE_ICONS: dict[str, list[tuple]] = {
    "hard-drive-download": [
        ("path", "M10 18h.01"),
        ("path", "M12 2v8"),
        ("path", "m15 7-3 3-3-3"),
        ("path", "M6 18h.01"),
        ("rect", 2.0, 14.0, 20.0, 8.0, 2.0),
    ],
    "cloud-download": [
        ("path", "M12 21v-8"),
        ("path", "M5 16.748A7 7 0 1115.71 9h1.79a4.5 4.5 0 011.5 8.742"),
        ("path", "m9 18 3 3 3-3"),
    ],
    "download": [
        ("path", "M12 15V3"),
        ("path", "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"),
        ("path", "m7 10 5 5 5-5"),
    ],
    "clock-arrow-down": [
        ("path", "M12 6v6l2.422 1.211"),
        ("path", "m18 21-3-3"),
        ("path", "m21 18-3 3v-6"),
        ("path", "M21.83 13.849a10 10 0 10-8.565 8.073"),
    ],
    "clock": [
        ("circle", 12.0, 12.0, 10.0),
        ("path", "M12 6v6l4 2"),
    ],
    "rotate-ccw": [
        ("path", "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"),
        ("path", "M3 3v5h5"),
    ],
    "settings": [
        (
            "path",
            "M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 "
            "2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 "
            "2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 "
            "2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 "
            "2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831"
            "A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915",
        ),
        ("circle", 12.0, 12.0, 3.0),
    ],
    "menu": [
        ("path", "M4 5h16"),
        ("path", "M4 12h16"),
        ("path", "M4 19h16"),
    ],
    "link": [
        ("path", "M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"),
        ("path", "M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"),
    ],
    "clipboard-paste": [
        ("path", "M12 14h8"),
        ("path", "M16 4h2a2 2 0 012 2v2.37"),
        ("path", "m17 17 3-3-3-3"),
        ("path", "M8 4H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2v-.37"),
        ("rect", 8.0, 2.0, 8.0, 4.0, 1.0),
    ],
    "search": [
        ("path", "m21 21-4.34-4.34"),
        ("circle", 11.0, 11.0, 8.0),
    ],
    "folder": [
        ("path", "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"),
    ],
    "folder-open": [
        ("path", "m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"),
    ],
    "external-link": [
        ("path", "M15 3h6v6"),
        ("path", "M10 14 21 3"),
        ("path", "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"),
    ],
    "film": [
        ("rect", 3.0, 3.0, 18.0, 18.0, 2.0),
        ("path", "M7 3v18"),
        ("path", "M3 7.5h4"),
        ("path", "M3 12h18"),
        ("path", "M3 16.5h4"),
        ("path", "M17 3v18"),
        ("path", "M17 7.5h4"),
        ("path", "M17 16.5h4"),
    ],
    "audio-lines": [
        ("path", "M2 10v3"),
        ("path", "M6 6v11"),
        ("path", "M10 3v18"),
        ("path", "M14 8v7"),
        ("path", "M18 5v13"),
        ("path", "M22 10v3"),
    ],
    "sliders-horizontal": [
        ("path", "M10 5H3"),
        ("path", "M12 19H3"),
        ("path", "M14 3v4"),
        ("path", "M16 17v4"),
        ("path", "M21 12h-9"),
        ("path", "M21 19h-5"),
        ("path", "M21 5h-7"),
        ("path", "M8 10v4"),
        ("path", "M8 12H3"),
    ],
    "check": [
        ("path", "M20 6 9 17l-5-5"),
    ],
    "circle-check": [
        ("circle", 12.0, 12.0, 10.0),
        ("path", "m16 9-5.5 5.5L8 12"),
    ],
    "x": [
        ("path", "M18 6 6 18"),
        ("path", "m6 6 12 12"),
    ],
    "circle-x": [
        ("circle", 12.0, 12.0, 10.0),
        ("path", "m15 9-6 6"),
        ("path", "m9 9 6 6"),
    ],
    "chevron-down": [
        ("path", "m6 9 6 6 6-6"),
    ],
    "chevron-up": [
        ("path", "m18 15-6-6-6 6"),
    ],
    "info": [
        ("circle", 12.0, 12.0, 10.0),
        ("path", "M12 16v-4"),
        ("path", "M12 8h.01"),
    ],
    "moon": [
        ("path", "M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401"),
    ],
    "sun": [
        ("circle", 12.0, 12.0, 4.0),
        ("path", "M12 2v2"),
        ("path", "M12 20v2"),
        ("path", "m4.93 4.93 1.41 1.41"),
        ("path", "m17.66 17.66 1.41 1.41"),
        ("path", "M2 12h2"),
        ("path", "M20 12h2"),
        ("path", "m6.34 17.66-1.41 1.41"),
        ("path", "m19.07 4.93-1.41 1.41"),
    ],
    "globe": [
        ("circle", 12.0, 12.0, 10.0),
        ("path", "M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"),
        ("path", "M2 12h20"),
    ],
    "trash": [
        ("path", "M10 11v6"),
        ("path", "M14 11v6"),
        ("path", "M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"),
        ("path", "M3 6h18"),
        ("path", "M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"),
    ],
    "shield-check": [
        ("path", "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"),
        ("path", "m9 12 2 2 4-4"),
    ],
    "refresh-cw": [
        ("path", "M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"),
        ("path", "M21 3v5h-5"),
        ("path", "M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"),
        ("path", "M8 16H3v5"),
    ],
    "wrench": [
        ("path", "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z"),
    ],
    "disc-3": [
        ("circle", 12.0, 12.0, 10.0),
        ("path", "M6 12c0-1.7.7-3.2 1.8-4.2"),
        ("circle", 12.0, 12.0, 2.0),
        ("path", "M18 12c0 1.7-.7 3.2-1.8 4.2"),
    ],
}

_LUCIDE_ALIASES: dict[str, str] = {
    "history": "clock-arrow-down",
    "paste": "clipboard-paste",
    "external": "external-link",
    "video": "film",
    "audio": "audio-lines",
    "sliders": "sliders-horizontal",
    "close": "x",
    "chevron_down": "chevron-down",
    "chevron_up": "chevron-up",
    "repair": "wrench",
}

_SVG_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_LUCIDE_PATH_CACHE: dict[str, list[tuple[QPainterPath, bool]]] = {}


def _svg_read_num(d: str, idx: int) -> tuple[float, int]:
    while idx < len(d) and d[idx] in " \t\r\n,":
        idx += 1
    m = _SVG_NUM_RE.match(d, idx)
    if not m:
        raise ValueError(f"Invalid SVG path number at {idx}: {d!r}")
    return float(m.group(0)), m.end()


def _svg_read_flag(d: str, idx: int) -> tuple[int, int]:
    while idx < len(d) and d[idx] in " \t\r\n,":
        idx += 1
    if idx >= len(d) or d[idx] not in "01":
        raise ValueError(f"Invalid SVG arc flag at {idx}: {d!r}")
    return int(d[idx]), idx + 1


def _append_svg_arc(
    path: QPainterPath,
    x1: float,
    y1: float,
    rx: float,
    ry: float,
    phi_deg: float,
    fa: int,
    fs: int,
    x2: float,
    y2: float,
) -> None:
    if x1 == x2 and y1 == y2:
        return
    rx, ry = abs(rx), abs(ry)
    if rx == 0.0 or ry == 0.0:
        path.lineTo(x2, y2)
        return

    phi = math.radians(phi_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx2 = (x1 - x2) / 2.0
    dy2 = (y1 - y2) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s

    rx2, ry2 = rx * rx, ry * ry
    x1p2, y1p2 = x1p * x1p, y1p * y1p
    num = max(0.0, rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2)
    den = rx2 * y1p2 + ry2 * x1p2
    factor = math.sqrt(num / den) if den != 0.0 else 0.0
    if fa == fs:
        factor = -factor

    cxp = factor * (rx * y1p) / ry
    cyp = factor * -(ry * x1p) / rx
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    def _vec_ang(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        mag = math.hypot(ux, uy) * math.hypot(vx, vy)
        ang = math.acos(max(-1.0, min(1.0, dot / mag))) if mag else 0.0
        return -ang if (ux * vy - uy * vx) < 0.0 else ang

    theta1 = _vec_ang(1.0, 0.0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dtheta = _vec_ang(
        (x1p - cxp) / rx,
        (y1p - cyp) / ry,
        (-x1p - cxp) / rx,
        (-y1p - cyp) / ry,
    )
    if fs == 0 and dtheta > 0.0:
        dtheta -= 2.0 * math.pi
    elif fs == 1 and dtheta < 0.0:
        dtheta += 2.0 * math.pi

    segs = max(1, int(math.ceil(abs(dtheta) / (math.pi / 2.0))))
    delta = dtheta / segs
    alpha = (4.0 / 3.0) * math.tan(delta / 4.0)

    for i in range(segs):
        t1 = theta1 + i * delta
        t2 = t1 + delta
        c1, s1 = math.cos(t1), math.sin(t1)
        c2, s2 = math.cos(t2), math.sin(t2)

        def _map_pt(px: float, py: float) -> QPointF:
            sx_pt, sy_pt = rx * px, ry * py
            return QPointF(cx + cos_p * sx_pt - sin_p * sy_pt, cy + sin_p * sx_pt + cos_p * sy_pt)

        cp1 = _map_pt(c1 - alpha * s1, s1 + alpha * c1)
        cp2 = _map_pt(c2 + alpha * s2, s2 - alpha * c2)
        end = QPointF(x2, y2) if i == segs - 1 else _map_pt(c2, s2)
        path.cubicTo(cp1, cp2, end)


def _svg_d_to_qpath(d: str) -> QPainterPath:
    path = QPainterPath()
    idx, n = 0, len(d)
    cmd = ""
    cx = cy = sx = sy = 0.0

    while idx < n:
        while idx < n and d[idx] in " \t\r\n,":
            idx += 1
        if idx >= n:
            break
        if d[idx].isalpha():
            cmd = d[idx]
            idx += 1

        if cmd in ("Z", "z"):
            path.closeSubpath()
            cx, cy = sx, sy
            continue

        if cmd in ("M", "m"):
            x, idx = _svg_read_num(d, idx)
            y, idx = _svg_read_num(d, idx)
            if cmd == "m":
                x += cx
                y += cy
            cx, cy = x, y
            sx, sy = x, y
            path.moveTo(cx, cy)
            cmd = "L" if cmd == "M" else "l"
        elif cmd in ("L", "l"):
            x, idx = _svg_read_num(d, idx)
            y, idx = _svg_read_num(d, idx)
            if cmd == "l":
                x += cx
                y += cy
            cx, cy = x, y
            path.lineTo(cx, cy)
        elif cmd in ("H", "h"):
            x, idx = _svg_read_num(d, idx)
            if cmd == "h":
                x += cx
            cx = x
            path.lineTo(cx, cy)
        elif cmd in ("V", "v"):
            y, idx = _svg_read_num(d, idx)
            if cmd == "v":
                y += cy
            cy = y
            path.lineTo(cx, cy)
        elif cmd in ("C", "c"):
            x1, idx = _svg_read_num(d, idx)
            y1, idx = _svg_read_num(d, idx)
            x2, idx = _svg_read_num(d, idx)
            y2, idx = _svg_read_num(d, idx)
            x, idx = _svg_read_num(d, idx)
            y, idx = _svg_read_num(d, idx)
            if cmd == "c":
                x1 += cx
                y1 += cy
                x2 += cx
                y2 += cy
                x += cx
                y += cy
            path.cubicTo(x1, y1, x2, y2, x, y)
            cx, cy = x, y
        elif cmd in ("A", "a"):
            rx, idx = _svg_read_num(d, idx)
            ry, idx = _svg_read_num(d, idx)
            rot, idx = _svg_read_num(d, idx)
            fa, idx = _svg_read_flag(d, idx)
            fs, idx = _svg_read_flag(d, idx)
            x, idx = _svg_read_num(d, idx)
            y, idx = _svg_read_num(d, idx)
            if cmd == "a":
                x += cx
                y += cy
            _append_svg_arc(path, cx, cy, rx, ry, rot, fa, fs, x, y)
            cx, cy = x, y
    return path


def _compile_lucide_icon(name: str) -> list[tuple[QPainterPath, bool]]:
    key = _LUCIDE_ALIASES.get(name, name)
    if key in _LUCIDE_PATH_CACHE:
        return _LUCIDE_PATH_CACHE[key]

    shapes: list[tuple[QPainterPath, bool]] = []
    for elem in LUCIDE_ICONS.get(key, ()):
        kind = elem[0]
        if kind == "path":
            filled = bool(elem[2]) if len(elem) > 2 else False
            shapes.append((_svg_d_to_qpath(elem[1]), filled))
        elif kind == "circle":
            _, cx, cy, r = elem[:4]
            filled = bool(elem[4]) if len(elem) > 4 else False
            p = QPainterPath()
            p.addEllipse(QPointF(cx, cy), r, r)
            shapes.append((p, filled))
        elif kind == "rect":
            _, x, y, w, h, rx = elem[:6]
            p = QPainterPath()
            p.addRoundedRect(QRectF(x, y, w, h), rx, rx)
            shapes.append((p, False))
        elif kind == "line":
            _, x1, y1, x2, y2 = elem[:5]
            p = QPainterPath()
            p.moveTo(x1, y1)
            p.lineTo(x2, y2)
            shapes.append((p, False))

    _LUCIDE_PATH_CACHE[key] = shapes
    return shapes


def draw_lucide_icon(
    painter: QPainter,
    name: str,
    rect: QRectF,
    color: QColor,
    stroke_width: float | None = None,
) -> None:
    """Draw authentic 24x24 Lucide vector icons at any DPI with crisp rounded strokes."""
    shapes = _compile_lucide_icon(name)
    if not shapes:
        return

    s = min(rect.width(), rect.height())
    if s <= 0:
        return

    scale = s / 24.0
    dx = rect.x() + (rect.width() - s) / 2.0
    dy = rect.y() + (rect.height() - s) / 2.0
    effective_sw = stroke_width if stroke_width is not None else max(1.35, s * (2.0 / 24.0))

    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.translate(dx, dy)
    painter.scale(scale, scale)

    pen = QPen(color, effective_sw / scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    for qpath, filled in shapes:
        if filled:
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
        else:
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(qpath)

    painter.restore()


# Backwards compatibility alias
draw_fluent_icon = draw_lucide_icon


def render_app_icon_pixmap(size: int, theme: ThemeMode = "dark") -> QPixmap:
    """Render StreamVault's Windows 11 Lucide app icon ('hard-drive-download') badge."""
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)

    m = max(1.0, size * 0.04)
    rect = QRectF(m, m, size - 2.0 * m, size - 2.0 * m)
    radius = size * 0.24

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    if theme == "dark":
        grad.setColorAt(0.0, QColor("#005FB8"))
        grad.setColorAt(0.55, QColor("#008AD8"))
        grad.setColorAt(1.0, QColor("#60CDFF"))
    else:
        grad.setColorAt(0.0, QColor("#004B91"))
        grad.setColorAt(0.55, QColor("#0067C0"))
        grad.setColorAt(1.0, QColor("#29A8F0"))

    painter.setPen(QPen(QColor(255, 255, 255, 55), max(1.0, size * 0.03)))
    painter.setBrush(grad)
    painter.drawRoundedRect(rect, radius, radius)

    pad = size * 0.22
    icon_rect = QRectF(pad, pad, size - 2.0 * pad, size - 2.0 * pad)
    draw_lucide_icon(
        painter,
        APP_ICON_NAME,
        icon_rect,
        QColor("#FFFFFF"),
        stroke_width=max(1.5, icon_rect.width() * (2.2 / 24.0)),
    )
    painter.end()
    return pix


def build_app_icon(theme: ThemeMode = "dark") -> QIcon:
    """Build multi-resolution QIcon for taskbar, titlebar, and Alt+Tab."""
    icon = QIcon()
    for sz in (16, 20, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_app_icon_pixmap(sz, theme))
    return icon


class AppIconBadge(QWidget):
    """Crisp StreamVault Lucide app icon badge widget."""

    def __init__(self, size: int = 28, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, event) -> None:
        theme = getattr(self.window(), "theme_mode", "dark")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        dpr = max(1.0, self.devicePixelRatioF())
        px = render_app_icon_pixmap(int(round(self.width() * dpr)), theme)
        px.setDevicePixelRatio(dpr)
        painter.drawPixmap(0, 0, px)


class FluentIconLabel(QWidget):
    """Standalone vector Lucide icon widget that adapts automatically to theme."""

    def __init__(
        self,
        icon_name: str,
        size: int = 18,
        accent: bool = False,
        muted: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._accent = accent
        self._muted = muted
        self.setFixedSize(size, size)

    def setIconName(self, name: str) -> None:
        self._icon_name = name
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]
        if self._accent:
            color = QColor(p["accent"])
        elif self._muted:
            color = QColor(p["text_sec"])
        else:
            color = QColor(p["text"])
        draw_lucide_icon(painter, self._icon_name, QRectF(1, 1, self.width() - 2, self.height() - 2), color)


def apply_win11_dwm(widget: QWidget, theme: ThemeMode = "dark") -> None:
    """Apply native Windows 11 DWM dark mode, rounded corners, and Mica backdrop."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        dwmapi = ctypes.windll.dwmapi
        use_dark = ctypes.c_int(1 if theme == "dark" else 0)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(use_dark), ctypes.sizeof(use_dark))
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        corner_pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))
        # DWMWA_SYSTEMBACKDROP_TYPE = 38, DWMSBT_MAINWINDOW = 2 (Mica)
        backdrop = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
    except Exception:
        pass


def build_qss(theme: ThemeMode) -> str:
    p = PALETTES[theme]
    return f"""
    QMainWindow, QWidget#RootWindow {{
        background-color: {p['bg']};
        color: {p['text']};
        font-family: "Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QWidget {{
        color: {p['text']};
        font-family: "Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", sans-serif;
    }}
    QFrame#NavRail {{
        background-color: {p['nav_bg']};
        border: none;
    }}
    QFrame#ContentViewport {{
        background-color: {p['content_bg']};
        border-top: 1px solid {p['border']};
        border-left: 1px solid {p['border']};
        border-top-left-radius: 10px;
    }}
    QFrame#CardDivider {{
        background-color: {p['divider']};
        max-height: 1px;
        min-height: 1px;
        border: none;
    }}
    QLabel#PageTitle {{
        font-family: "Segoe UI Variable Display", "Segoe UI Variable", "Segoe UI", sans-serif;
        font-size: 26px;
        font-weight: 600;
        color: {p['text']};
    }}
    QLabel#SectionTitle {{
        font-size: 14px;
        font-weight: 600;
        color: {p['text']};
    }}
    QLabel#MutedLabel {{
        font-size: 12px;
        color: {p['text_sec']};
    }}
    QLabel#PillBadge {{
        background-color: {p['accent_subtle']};
        color: {p['accent']};
        border: 1px solid {p['border']};
        border-radius: 10px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLineEdit, QPlainTextEdit {{
        background-color: {p['input_bg']};
        color: {p['text']};
        border: 1px solid {p['border_strong']};
        border-bottom: 2px solid {p['text_muted']};
        border-radius: 6px;
        padding: 7px 11px;
        font-size: 13px;
        selection-background-color: {p['accent']};
        selection-color: {p['accent_text']};
    }}
    QLineEdit:hover, QPlainTextEdit:hover {{
        border: 1px solid {p['border_highlight']};
        border-bottom: 2px solid {p['text_sec']};
    }}
    QLineEdit:focus, QPlainTextEdit:focus {{
        border: 1px solid {p['border_strong']};
        border-bottom: 2px solid {p['accent']};
    }}
    QComboBox {{
        background-color: {p['btn_bg']};
        color: {p['text']};
        border: 1px solid {p['btn_border']};
        border-radius: 6px;
        padding: 6px 12px;
        min-height: 22px;
        font-size: 13px;
    }}
    QComboBox:hover {{
        background-color: {p['btn_hover']};
    }}
    QComboBox:disabled {{
        color: {p['text_muted']};
        background-color: {p['card']};
        border-color: {p['border']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 26px;
    }}
    QComboBox::down-arrow {{
        image: none;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {p['text_sec']};
        margin-right: 8px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p['card']};
        color: {p['text']};
        border: 1px solid {p['border_strong']};
        border-radius: 8px;
        selection-background-color: {p['nav_active']};
        selection-color: {p['text']};
        padding: 4px;
        outline: 0;
    }}
    QComboBox QAbstractItemView::item {{
        min-height: 28px;
        padding: 4px 10px;
        border-radius: 5px;
    }}
    QComboBox QAbstractItemView::item:hover {{
        background-color: {p['nav_hover']};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 4px 2px 4px 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {p['scroll_thumb']};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    """


class CardDivider(QFrame):
    """Subtle 1px WinUI 3 horizontal divider inside cards."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardDivider")
        self.setFixedHeight(1)


class FluentComboBox(QComboBox):
    """Windows 11 ComboBox with smooth hover/open transitions and rotating chevron arrow."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)

        self._hover_t = 0.0
        self._open_t = 0.0
        self._arrow_angle = 0.0
        self._content_alpha = 1.0

        self._hover_anim = QPropertyAnimation(self, b"hover_t", self)
        self._hover_anim.setDuration(130)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._open_anim = QPropertyAnimation(self, b"open_t", self)
        self._open_anim.setDuration(180)
        self._open_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._arrow_anim = QPropertyAnimation(self, b"arrow_angle", self)
        self._arrow_anim.setDuration(200)
        self._arrow_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._pulse_anim = QPropertyAnimation(self, b"content_alpha", self)
        self._pulse_anim.setDuration(220)
        self._pulse_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._popup_anim: QPropertyAnimation | None = None

    def get_hover_t(self) -> float:
        return self._hover_t

    def set_hover_t(self, val: float) -> None:
        self._hover_t = val
        self.update()

    hover_t = Property(float, get_hover_t, set_hover_t)

    def get_open_t(self) -> float:
        return self._open_t

    def set_open_t(self, val: float) -> None:
        self._open_t = val
        self.update()

    open_t = Property(float, get_open_t, set_open_t)

    def get_arrow_angle(self) -> float:
        return self._arrow_angle

    def set_arrow_angle(self, val: float) -> None:
        self._arrow_angle = val
        self.update()

    arrow_angle = Property(float, get_arrow_angle, set_arrow_angle)

    def get_content_alpha(self) -> float:
        return self._content_alpha

    def set_content_alpha(self, val: float) -> None:
        self._content_alpha = val
        self.update()

    content_alpha = Property(float, get_content_alpha, set_content_alpha)

    def pulseTransition(self) -> None:
        """Smoothly fade-pulse text & highlight when combo options change."""
        self._pulse_anim.stop()
        self._pulse_anim.setStartValue(0.25)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.start()

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def showPopup(self) -> None:
        self._arrow_anim.stop()
        self._arrow_anim.setStartValue(self._arrow_angle)
        self._arrow_anim.setEndValue(180.0)
        self._arrow_anim.start()

        self._open_anim.stop()
        self._open_anim.setStartValue(self._open_t)
        self._open_anim.setEndValue(1.0)
        self._open_anim.start()

        super().showPopup()

        popup = self.view().window()
        if popup and popup is not self.window():
            popup.setWindowOpacity(0.0)
            anim = QPropertyAnimation(popup, b"windowOpacity", self)
            anim.setDuration(140)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            self._popup_anim = anim
            anim.start()

    def hidePopup(self) -> None:
        super().hidePopup()
        self._arrow_anim.stop()
        self._arrow_anim.setStartValue(self._arrow_angle)
        self._arrow_anim.setEndValue(0.0)
        self._arrow_anim.start()

        self._open_anim.stop()
        self._open_anim.setStartValue(self._open_t)
        self._open_anim.setEndValue(0.0)
        self._open_anim.start()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]
        enabled = self.isEnabled()

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        if not enabled:
            bg = QColor(p["card"])
            border = QColor(p["border"])
            fg = QColor(p["text_muted"])
        else:
            bg = _lerp_color(QColor(p["btn_bg"]), QColor(p["btn_hover"]), self._hover_t)
            bg = _lerp_color(bg, QColor(p["card_alt"]), self._open_t * 0.6)
            border = _lerp_color(QColor(p["btn_border"]), QColor(p["border_highlight"]), self._hover_t)
            fg = QColor(p["text"])

        painter.setPen(QPen(border, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 6.0, 6.0)

        # Subtle WinUI 3 top specular highlight
        if enabled:
            spec = QColor(255, 255, 255, 22 if theme == "dark" else 160)
            painter.setPen(QPen(spec, 1.0))
            painter.drawLine(QPointF(7.0, 1.2), QPointF(self.width() - 7.0, 1.2))

        # Accent underline when popup is open
        if enabled and self._open_t > 0.01:
            accent = QColor(p["accent"])
            accent.setAlpha(int(255 * self._open_t))
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(
                QRectF(6.0, self.height() - 2.5, self.width() - 12.0, 2.0),
                1.0,
                1.0,
            )

        # Selected text with pulse opacity
        text_fg = QColor(fg)
        text_fg.setAlpha(int(fg.alpha() * self._content_alpha))
        painter.setPen(text_fg)
        font = QFont("Segoe UI Variable Text", 10)
        painter.setFont(font)
        avail_w = max(10, self.width() - 42)
        elided = painter.fontMetrics().elidedText(self.currentText(), Qt.ElideRight, avail_w)
        painter.drawText(QRectF(12.0, 0.0, float(avail_w), float(self.height())), Qt.AlignVCenter | Qt.AlignLeft, elided)

        # Rotating chevron arrow on the right
        arrow_color = _lerp_color(QColor(p["text_sec"]), QColor(p["accent"]), self._open_t) if enabled else QColor(p["text_muted"])
        cx = self.width() - 18.0
        cy = self.height() / 2.0
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self._arrow_angle)
        draw_fluent_icon(painter, "chevron_down", QRectF(-6.0, -6.0, 12.0, 12.0), arrow_color, stroke_width=1.65)
        painter.restore()


class FluentCard(QFrame):
    """Windows 11 rounded card container with subtle top elevation highlight and optional hover lift."""

    def __init__(
        self,
        parent: QWidget | None = None,
        alt: bool = False,
        interactive: bool = False,
    ) -> None:
        super().__init__(parent)
        self._alt = alt
        self._interactive = interactive
        self._hover_t = 0.0
        self._anim = QPropertyAnimation(self, b"hover_t", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setAttribute(Qt.WA_Hover, interactive)

    def get_hover_t(self) -> float:
        return self._hover_t

    def set_hover_t(self, val: float) -> None:
        self._hover_t = val
        self.update()

    hover_t = Property(float, get_hover_t, set_hover_t)

    def enterEvent(self, event) -> None:
        if self._interactive:
            self._anim.stop()
            self._anim.setStartValue(self._hover_t)
            self._anim.setEndValue(1.0)
            self._anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._interactive:
            self._anim.stop()
            self._anim.setStartValue(self._hover_t)
            self._anim.setEndValue(0.0)
            self._anim.start()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        base = QColor(p["card_alt"] if self._alt else p["card"])
        hover = QColor(p["card_hover"])
        fill = _lerp_color(base, hover, self._hover_t)

        border_base = QColor(p["border"])
        border_hover = QColor(p["border_strong"])
        border = _lerp_color(border_base, border_hover, self._hover_t)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 8.0, 8.0)

        # Subtle WinUI 3 top inner specular highlight
        if theme == "dark":
            painter.setPen(QPen(QColor(255, 255, 255, 13), 1.0))
            painter.drawLine(QPointF(9.0, 1.5), QPointF(self.width() - 9.0, 1.5))


class FluentButton(QPushButton):
    """Animated Windows 11 WinUI 3 button ('standard', 'accent', 'danger', 'subtle')."""

    def __init__(
        self,
        text: str = "",
        variant: Literal["standard", "accent", "danger", "subtle"] = "standard",
        icon_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._variant: Literal["standard", "accent", "danger", "subtle"] = variant
        self._icon_name = icon_name
        self._hover_t = 0.0
        self._press_t = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(34)

        self._hover_anim = QPropertyAnimation(self, b"hover_t", self)
        self._hover_anim.setDuration(120)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._press_anim = QPropertyAnimation(self, b"press_t", self)
        self._press_anim.setDuration(80)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)

        self.setVariant(variant)

    def get_hover_t(self) -> float:
        return self._hover_t

    def set_hover_t(self, val: float) -> None:
        self._hover_t = val
        self.update()

    hover_t = Property(float, get_hover_t, set_hover_t)

    def get_press_t(self) -> float:
        return self._press_t

    def set_press_t(self, val: float) -> None:
        self._press_t = val
        self.update()

    press_t = Property(float, get_press_t, set_press_t)

    def setIconName(self, icon_name: str | None) -> None:
        self._icon_name = icon_name
        self.updateGeometry()
        self.update()

    def setVariant(self, variant: Literal["standard", "accent", "danger", "subtle"]) -> None:
        self._variant = variant
        self.update()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        text = self.text()
        w = fm.horizontalAdvance(text) + (32 if text else 16)
        if self._icon_name:
            w += 20 if text else 16
        return QSize(max(34, w), 34)

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.LeftButton:
            self._press_anim.stop()
            self._press_anim.setStartValue(self._press_t)
            self._press_anim.setEndValue(1.0)
            self._press_anim.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._press_anim.stop()
        self._press_anim.setStartValue(self._press_t)
        self._press_anim.setEndValue(0.0)
        self._press_anim.start()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]
        enabled = self.isEnabled()

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)

        if self._variant == "accent":
            if not enabled:
                bg = QColor(p["border"])
                fg = QColor(p["text_muted"])
                border = bg
            else:
                bg = _lerp_color(QColor(p["accent"]), QColor(p["accent_hover"]), self._hover_t)
                bg = _lerp_color(bg, QColor(p["accent_pressed"]), self._press_t)
                fg = QColor(p["accent_text"])
                border = bg
        elif self._variant == "danger":
            base_bg = QColor(p["danger_bg"])
            base_bg.setAlpha(0)
            hover_bg = QColor(p["danger_solid"])
            bg = _lerp_color(base_bg, hover_bg, self._hover_t)
            if not enabled:
                fg = QColor(p["text_muted"])
                border = QColor(p["border"])
            else:
                fg = _lerp_color(QColor(p["danger"]), QColor("#FFFFFF"), self._hover_t)
                border = _lerp_color(QColor(p["danger"]), hover_bg, self._hover_t)
        elif self._variant == "subtle":
            base_bg = QColor(p["nav_hover"])
            base_bg.setAlpha(0)
            bg = _lerp_color(base_bg, QColor(p["nav_hover"]), self._hover_t)
            bg = _lerp_color(bg, QColor(p["nav_active"]), self._press_t)
            fg = QColor(p["text"] if enabled else p["text_muted"])
            border = QColor(0, 0, 0, 0)
        else:  # standard
            if not enabled:
                bg = QColor(p["card"])
                fg = QColor(p["text_muted"])
                border = QColor(p["border"])
            else:
                bg = _lerp_color(QColor(p["btn_bg"]), QColor(p["btn_hover"]), self._hover_t)
                bg = _lerp_color(bg, QColor(p["btn_pressed"]), self._press_t)
                fg = QColor(p["text"])
                border = QColor(p["btn_border"])

        painter.setPen(QPen(border, 1.0) if border.alpha() > 0 else Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 6.0, 6.0)

        # WinUI 3 top elevation specular edge
        if enabled and self._variant in ("standard", "accent"):
            spec = QColor(255, 255, 255, 48 if self._variant == "accent" else (24 if theme == "dark" else 180))
            painter.setPen(QPen(spec, 1.0))
            painter.drawLine(QPointF(7.0, 1.2), QPointF(self.width() - 7.0, 1.2))

        # Slight tactile press offset
        y_off = 0.8 * self._press_t
        font = QFont("Segoe UI Variable Text", 10)
        font.setWeight(QFont.DemiBold if self._variant in ("accent", "danger") else QFont.Medium)
        painter.setFont(font)
        painter.setPen(fg)

        text = self.text()
        if self._icon_name and text:
            fm = painter.fontMetrics()
            icon_sz = 14.0
            gap = 7.0
            total_w = icon_sz + gap + fm.horizontalAdvance(text)
            start_x = (self.width() - total_w) / 2.0
            icon_rect = QRectF(start_x, (self.height() - icon_sz) / 2.0 + y_off, icon_sz, icon_sz)
            draw_fluent_icon(painter, self._icon_name, icon_rect, fg, stroke_width=1.6)
            text_rect = QRectF(start_x + icon_sz + gap, y_off, fm.horizontalAdvance(text) + 4, self.height())
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, text)
        elif self._icon_name:
            icon_sz = 16.0
            icon_rect = QRectF(
                (self.width() - icon_sz) / 2.0,
                (self.height() - icon_sz) / 2.0 + y_off,
                icon_sz,
                icon_sz,
            )
            draw_fluent_icon(painter, self._icon_name, icon_rect, fg, stroke_width=1.6)
        else:
            painter.drawText(QRectF(0, y_off, self.width(), self.height()), Qt.AlignCenter, text)


class FluentToggle(QCheckBox):
    """Animated Windows 11 WinUI 3 ToggleSwitch with color, position, and knob-scale animation."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(42, 22)
        self._knob_pos = 23.0 if checked else 4.0
        self._color_t = 1.0 if checked else 0.0
        self._knob_r = 6.0

        self._pos_anim = QPropertyAnimation(self, b"knob_pos", self)
        self._pos_anim.setDuration(170)
        self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._col_anim = QPropertyAnimation(self, b"color_t", self)
        self._col_anim.setDuration(170)
        self._col_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._r_anim = QPropertyAnimation(self, b"knob_r", self)
        self._r_anim.setDuration(110)
        self._r_anim.setEasingCurve(QEasingCurve.OutCubic)

        self.toggled.connect(self._animate)

    def get_knob_pos(self) -> float:
        return self._knob_pos

    def set_knob_pos(self, value: float) -> None:
        self._knob_pos = value
        self.update()

    knob_pos = Property(float, get_knob_pos, set_knob_pos)

    def get_color_t(self) -> float:
        return self._color_t

    def set_color_t(self, value: float) -> None:
        self._color_t = value
        self.update()

    color_t = Property(float, get_color_t, set_color_t)

    def get_knob_r(self) -> float:
        return self._knob_r

    def set_knob_r(self, value: float) -> None:
        self._knob_r = value
        self.update()

    knob_r = Property(float, get_knob_r, set_knob_r)

    def _animate(self, checked: bool) -> None:
        self._pos_anim.stop()
        self._pos_anim.setStartValue(self._knob_pos)
        self._pos_anim.setEndValue(23.0 if checked else 4.0)
        self._pos_anim.start()

        self._col_anim.stop()
        self._col_anim.setStartValue(self._color_t)
        self._col_anim.setEndValue(1.0 if checked else 0.0)
        self._col_anim.start()

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._r_anim.stop()
            self._r_anim.setStartValue(self._knob_r)
            self._r_anim.setEndValue(7.0)
            self._r_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._r_anim.stop()
        self._r_anim.setStartValue(self._knob_r)
        self._r_anim.setEndValue(6.0)
        self._r_anim.start()
        super().leaveEvent(event)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        off_bg = QColor(p["input_bg"])
        on_bg = QColor(p["accent"])
        bg = _lerp_color(off_bg, on_bg, self._color_t)

        off_border = QColor(p["border_strong"])
        border = _lerp_color(off_border, on_bg, self._color_t)

        off_knob = QColor(p["text_sec"])
        on_knob = QColor(p["accent_text"])
        knob = _lerp_color(off_knob, on_knob, self._color_t)

        if not self.isEnabled():
            bg.setAlpha(110)
            border.setAlpha(110)
            knob.setAlpha(120)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setPen(QPen(border, 1.2))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 10.0, 10.0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(knob)
        cy = self.height() / 2.0
        cx = self._knob_pos + 7.0
        painter.drawEllipse(QPointF(cx, cy), self._knob_r, self._knob_r)


class FluentCheckBox(QCheckBox):
    """Animated Windows 11 WinUI 3 CheckBox with Lucide 'check' tick."""

    def __init__(self, checked: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(20, 20)
        self._check_t = 1.0 if checked else 0.0
        self._hover_t = 0.0

        self._check_anim = QPropertyAnimation(self, b"check_t", self)
        self._check_anim.setDuration(140)
        self._check_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._hover_anim = QPropertyAnimation(self, b"hover_t", self)
        self._hover_anim.setDuration(110)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)

        self.toggled.connect(self._animate_check)

    def get_check_t(self) -> float:
        return self._check_t

    def set_check_t(self, value: float) -> None:
        self._check_t = value
        self.update()

    check_t = Property(float, get_check_t, set_check_t)

    def get_hover_t(self) -> float:
        return self._hover_t

    def set_hover_t(self, value: float) -> None:
        self._hover_t = value
        self.update()

    hover_t = Property(float, get_hover_t, set_hover_t)

    def _animate_check(self, checked: bool) -> None:
        self._check_anim.stop()
        self._check_anim.setStartValue(self._check_t)
        self._check_anim.setEndValue(1.0 if checked else 0.0)
        self._check_anim.start()

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        off_bg = _lerp_color(QColor(p["input_bg"]), QColor(p["btn_hover"]), self._hover_t)
        on_bg = _lerp_color(QColor(p["accent"]), QColor(p["accent_hover"]), self._hover_t * 0.65)
        bg = _lerp_color(off_bg, on_bg, self._check_t)

        off_border = _lerp_color(QColor(p["border_strong"]), QColor(p["text_sec"]), self._hover_t)
        border = _lerp_color(off_border, on_bg, self._check_t)

        if not self.isEnabled():
            bg.setAlpha(110)
            border.setAlpha(110)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        painter.setPen(QPen(border, 1.35))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 4.5, 4.5)

        if self._check_t > 0.05:
            tick_color = QColor(p["accent_text"])
            tick_color.setAlpha(int(255 * min(1.0, self._check_t)))
            pad = 3.5 + (1.0 - self._check_t) * 2.0
            draw_lucide_icon(
                painter,
                "check",
                QRectF(pad, pad, self.width() - 2.0 * pad, self.height() - 2.0 * pad),
                tick_color,
                stroke_width=2.1,
            )


class FluentSegmentedControl(QWidget):
    """Windows 11 segmented pill control with smoothly sliding indicator."""

    currentIndexChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[tuple[str, object, str | None]] = []
        self._current_index = 0
        self._hover_index = -1
        self._pill_x = 3.0
        self._pill_w = 0.0

        self.setFixedHeight(36)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

        self._anim_x = QPropertyAnimation(self, b"pill_x", self)
        self._anim_x.setDuration(210)
        self._anim_x.setEasingCurve(QEasingCurve.OutCubic)

        self._anim_w = QPropertyAnimation(self, b"pill_w", self)
        self._anim_w.setDuration(210)
        self._anim_w.setEasingCurve(QEasingCurve.OutCubic)

    def get_pill_x(self) -> float:
        return self._pill_x

    def set_pill_x(self, val: float) -> None:
        self._pill_x = val
        self.update()

    pill_x = Property(float, get_pill_x, set_pill_x)

    def get_pill_w(self) -> float:
        return self._pill_w

    def set_pill_w(self, val: float) -> None:
        self._pill_w = val
        self.update()

    pill_w = Property(float, get_pill_w, set_pill_w)

    def addItem(self, label: str, data: object = None, icon_name: str | None = None) -> None:
        self._items.append((label, data, icon_name))
        self._snap_pill()
        self.update()

    def setItemText(self, index: int, label: str) -> None:
        if 0 <= index < len(self._items):
            _, data, icon_name = self._items[index]
            self._items[index] = (label, data, icon_name)
            self.update()

    def currentIndex(self) -> int:
        return self._current_index

    def currentData(self) -> object:
        if 0 <= self._current_index < len(self._items):
            return self._items[self._current_index][1]
        return None

    def findData(self, data: object) -> int:
        for i, (_, d, _) in enumerate(self._items):
            if d == data:
                return i
        return -1

    def setCurrentIndex(self, index: int) -> None:
        if not self._items:
            return
        index = max(0, min(len(self._items) - 1, index))
        if index == self._current_index:
            return
        self._current_index = index
        self._animate_pill()
        if not self.signalsBlocked():
            self.currentIndexChanged.emit(index)

    def _segment_rect(self, index: int) -> QRectF:
        n = max(1, len(self._items))
        pad = 3.0
        usable_w = max(10.0, self.width() - pad * 2)
        seg_w = usable_w / n
        return QRectF(pad + index * seg_w, pad, seg_w, self.height() - pad * 2)

    def _snap_pill(self) -> None:
        if not self._items:
            return
        r = self._segment_rect(self._current_index)
        self._pill_x = r.x()
        self._pill_w = r.width()

    def _animate_pill(self) -> None:
        if not self._items:
            return
        target = self._segment_rect(self._current_index)
        self._anim_x.stop()
        self._anim_x.setStartValue(self._pill_x)
        self._anim_x.setEndValue(target.x())
        self._anim_x.start()

        self._anim_w.stop()
        self._anim_w.setStartValue(self._pill_w)
        self._anim_w.setEndValue(target.width())
        self._anim_w.start()

    def resizeEvent(self, event) -> None:
        self._snap_pill()
        super().resizeEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        hovered = -1
        for i in range(len(self._items)):
            if self._segment_rect(i).contains(pos):
                hovered = i
                break
        if hovered != self._hover_index:
            self._hover_index = hovered
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_index = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            pos = event.position()
            for i in range(len(self._items)):
                if self._segment_rect(i).contains(pos):
                    self.setCurrentIndex(i)
                    break
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        outer = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor(p["border"]), 1.0))
        painter.setBrush(QColor(p["seg_bg"]))
        painter.drawRoundedRect(outer, 7.0, 7.0)

        if not self._items:
            return

        # Hover tint on inactive segment
        if 0 <= self._hover_index < len(self._items) and self._hover_index != self._current_index:
            hr = self._segment_rect(self._hover_index)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p["nav_hover"]))
            painter.drawRoundedRect(hr, 5.0, 5.0)

        # Sliding active pill
        pill_rect = QRectF(self._pill_x, 3.0, max(10.0, self._pill_w), self.height() - 6.0)
        painter.setPen(QPen(QColor(p["border_strong"]), 1.0))
        painter.setBrush(QColor(p["seg_pill"]))
        painter.drawRoundedRect(pill_rect, 5.0, 5.0)

        # Accent bottom micro-bar on active pill
        bar_w = min(22.0, pill_rect.width() * 0.35)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["accent"]))
        painter.drawRoundedRect(
            QRectF(pill_rect.center().x() - bar_w / 2.0, pill_rect.bottom() - 2.5, bar_w, 2.5),
            1.2,
            1.2,
        )

        # Labels & Icons
        font = QFont("Segoe UI Variable Text", 10)
        for i, (label, _, icon_name) in enumerate(self._items):
            sr = self._segment_rect(i)
            is_active = i == self._current_index
            font.setWeight(QFont.DemiBold if is_active else QFont.Normal)
            painter.setFont(font)
            fg = QColor(p["text"] if is_active else p["text_sec"])
            painter.setPen(fg)
            if icon_name:
                fm = painter.fontMetrics()
                icon_sz = 13.0
                gap = 6.0
                total_w = icon_sz + gap + fm.horizontalAdvance(label)
                sx = sr.center().x() - total_w / 2.0
                draw_fluent_icon(
                    painter,
                    icon_name,
                    QRectF(sx, sr.center().y() - icon_sz / 2.0, icon_sz, icon_sz),
                    QColor(p["accent"]) if is_active else fg,
                    stroke_width=1.55,
                )
                painter.drawText(
                    QRectF(sx + icon_sz + gap, sr.y(), fm.horizontalAdvance(label) + 4, sr.height()),
                    Qt.AlignVCenter | Qt.AlignLeft,
                    label,
                )
            else:
                painter.drawText(sr, Qt.AlignCenter, label)


class FluentSlider(QSlider):
    """Windows 11 WinUI 3 slider with animated expanding inner accent thumb."""

    def __init__(self, orientation=Qt.Horizontal, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._inner_r = 4.5
        self._anim = QPropertyAnimation(self, b"inner_r", self)
        self._anim.setDuration(120)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setFixedHeight(26)
        self.setCursor(Qt.PointingHandCursor)

    def get_inner_r(self) -> float:
        return self._inner_r

    def set_inner_r(self, val: float) -> None:
        self._inner_r = val
        self.update()

    inner_r = Property(float, get_inner_r, set_inner_r)

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._anim.stop()
            self._anim.setStartValue(self._inner_r)
            self._anim.setEndValue(6.5)
            self._anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._inner_r)
        self._anim.setEndValue(4.5)
        self._anim.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.LeftButton:
            self._anim.stop()
            self._anim.setStartValue(self._inner_r)
            self._anim.setEndValue(3.8)
            self._anim.start()
            # Click-to-seek for smooth Windows 11 slider behavior
            span = max(1, self.width() - 20)
            ratio = max(0.0, min(1.0, (event.position().x() - 10.0) / span))
            val = self.minimum() + round(ratio * (self.maximum() - self.minimum()))
            self.setValue(val)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._inner_r)
        self._anim.setEndValue(6.5 if self.underMouse() else 4.5)
        self._anim.start()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        cy = self.height() / 2.0
        pad = 10.0
        track_w = max(10.0, self.width() - pad * 2)
        span = max(1, self.maximum() - self.minimum())
        ratio = (self.value() - self.minimum()) / span
        thumb_x = pad + ratio * track_w

        # Groove
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["border_strong"]))
        painter.drawRoundedRect(QRectF(pad, cy - 2.0, track_w, 4.0), 2.0, 2.0)

        # Active fill
        fill_color = QColor(p["accent"] if self.isEnabled() else p["text_muted"])
        painter.setBrush(fill_color)
        painter.drawRoundedRect(QRectF(pad, cy - 2.0, max(0.0, thumb_x - pad), 4.0), 2.0, 2.0)

        # Outer thumb ring
        painter.setPen(QPen(QColor(p["border_strong"]), 1.0))
        painter.setBrush(QColor(p["seg_pill"]))
        painter.drawEllipse(QPointF(thumb_x, cy), 9.0, 9.0)

        # Inner animated accent dot
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill_color)
        painter.drawEllipse(QPointF(thumb_x, cy), self._inner_r, self._inner_r)


class FluentProgressBar(QWidget):
    """Animated Windows 11 progress bar with smooth interpolation, shimmer, and indeterminate mode."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._minimum = 0
        self._maximum = 100
        self._target_val = 0.0
        self._visual_val = 0.0
        self._indeterminate = False
        self._shimmer_pos = -0.35

        self.setFixedHeight(6)

        self._val_anim = QPropertyAnimation(self, b"visual_val", self)
        self._val_anim.setDuration(220)
        self._val_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick_shimmer)

    def get_visual_val(self) -> float:
        return self._visual_val

    def set_visual_val(self, val: float) -> None:
        self._visual_val = val
        self.update()

    visual_val = Property(float, get_visual_val, set_visual_val)

    def setRange(self, minimum: int, maximum: int) -> None:
        self._minimum = minimum
        self._maximum = max(minimum + 1, maximum)
        self.update()

    def setTextVisible(self, visible: bool) -> None:
        pass

    def value(self) -> int:
        return int(round(self._target_val))

    def setIndeterminate(self, active: bool) -> None:
        self._indeterminate = active
        if active:
            if not self._timer.isActive():
                self._timer.start()
        elif not (0 < self._target_val < self._maximum):
            self._timer.stop()
        self.update()

    def setValue(self, val: int) -> None:
        clamped = float(max(self._minimum, min(self._maximum, val)))
        self._target_val = clamped
        if 0 < clamped < self._maximum:
            self._indeterminate = False
            if not self._timer.isActive():
                self._timer.start()
        elif not self._indeterminate:
            self._timer.stop()

        self._val_anim.stop()
        self._val_anim.setStartValue(self._visual_val)
        self._val_anim.setEndValue(clamped)
        self._val_anim.start()

    def _tick_shimmer(self) -> None:
        self._shimmer_pos += 0.024
        if self._shimmer_pos > 1.35:
            self._shimmer_pos = -0.35
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        w = float(self.width())
        h = float(self.height())
        track = QRectF(0.0, 0.0, w, h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["border"]))
        painter.drawRoundedRect(track, h / 2.0, h / 2.0)

        accent = QColor(p["accent"])

        if self._indeterminate:
            bar_w = w * 0.34
            bx = (self._shimmer_pos + 0.35) / 1.7 * (w + bar_w) - bar_w
            painter.save()
            clip = QPainterPath()
            clip.addRoundedRect(track, h / 2.0, h / 2.0)
            painter.setClipPath(clip)
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(bx, 0.0, bar_w, h), h / 2.0, h / 2.0)
            painter.restore()
            return

        span = max(1.0, float(self._maximum - self._minimum))
        frac = max(0.0, min(1.0, (self._visual_val - self._minimum) / span))
        if frac <= 0.0:
            return

        fill_w = max(h, w * frac)
        fill_rect = QRectF(0.0, 0.0, fill_w, h)
        painter.setBrush(accent)
        painter.drawRoundedRect(fill_rect, h / 2.0, h / 2.0)

        # Subtle moving shimmer highlight while active
        if 0.0 < frac < 1.0:
            painter.save()
            clip = QPainterPath()
            clip.addRoundedRect(fill_rect, h / 2.0, h / 2.0)
            painter.setClipPath(clip)
            sx = self._shimmer_pos * fill_w
            grad = QLinearGradient(sx - 45, 0, sx + 45, 0)
            grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            grad.setColorAt(0.5, QColor(255, 255, 255, 95))
            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(grad)
            painter.drawRect(fill_rect)
            painter.restore()


class FluentSpinner(QWidget):
    """Windows 11 WinUI 3 ProgressRing indeterminate spinner."""

    def __init__(self, size: int = 18, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angle = 0.0
        self._span = 90.0
        self._dir = 1
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step)
        self._running = False

    def start(self) -> None:
        self._running = True
        self.setVisible(True)
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self.setVisible(False)

    def _step(self) -> None:
        self._angle = (self._angle + 6.5) % 360.0
        self._span += 2.2 * self._dir
        if self._span >= 220.0:
            self._dir = -1
        elif self._span <= 45.0:
            self._dir = 1
        self.update()

    def paintEvent(self, event) -> None:
        if not self._running:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]
        pen = QPen(QColor(p["accent"]), 2.2, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(pen)
        m = 2.5
        rect = QRectF(m, m, self.width() - m * 2, self.height() - m * 2)
        painter.drawArc(rect, int(-self._angle * 16), int(-self._span * 16))


class CollapsibleSection(QWidget):
    """Smoothly expanding/collapsing container with height + opacity animation."""

    def __init__(self, expanded: bool = False, duration_ms: int = 220, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._expanded = expanded
        self._duration_ms = duration_ms

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)

        self._content = QWidget()
        self._root.addWidget(self._content)

        self._height_anim = QPropertyAnimation(self, b"maximumHeight", self)
        self._height_anim.setDuration(duration_ms)
        self._height_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._height_anim.finished.connect(self._on_anim_finished)

        self._opacity_anim: QPropertyAnimation | None = None

        if not expanded:
            self.setMaximumHeight(0)
            self.setVisible(False)

    def contentWidget(self) -> QWidget:
        return self._content

    def isExpanded(self) -> bool:
        return self._expanded

    def refreshHeight(self) -> None:
        """Ensure expanded collapsible section unlocks maxHeight when inner widgets resize."""
        if self._expanded and self._height_anim.state() == QPropertyAnimation.Stopped:
            self.setMaximumHeight(16777215)
            self.updateGeometry()

    def setExpanded(self, expanded: bool, animate: bool = True) -> None:
        if expanded == self._expanded and (not animate or self._height_anim.state() == QPropertyAnimation.Stopped):
            if expanded:
                self.refreshHeight()
            return
        self._expanded = expanded
        self._height_anim.stop()
        if self._opacity_anim:
            self._opacity_anim.stop()

        if self._content.layout():
            self._content.layout().activate()
        w = self.width()
        if w > 0 and self._content.hasHeightForWidth():
            target_h = self._content.heightForWidth(w)
        else:
            target_h = self._content.sizeHint().height()
        if target_h <= 0:
            self._content.adjustSize()
            target_h = self._content.sizeHint().height()

        if not animate:
            self.setVisible(expanded)
            self.setMaximumHeight(16777215 if expanded else 0)
            self.setGraphicsEffect(None)
            return

        effect = self._content.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(self._content)
            self._content.setGraphicsEffect(effect)

        if expanded:
            self.setVisible(True)
            start_h = max(0, self.height())
            self._height_anim.setStartValue(start_h)
            self._height_anim.setEndValue(target_h)
            effect.setOpacity(0.0)
            op = QPropertyAnimation(effect, b"opacity", self)
            op.setDuration(self._duration_ms)
            op.setStartValue(0.0)
            op.setEndValue(1.0)
            op.setEasingCurve(QEasingCurve.OutCubic)
            self._opacity_anim = op
            self._height_anim.start()
            op.start()
        else:
            start_h = max(0, self.height() or target_h)
            self.setMaximumHeight(start_h)
            self._height_anim.setStartValue(start_h)
            self._height_anim.setEndValue(0)
            effect.setOpacity(1.0)
            op = QPropertyAnimation(effect, b"opacity", self)
            op.setDuration(int(self._duration_ms * 0.8))
            op.setStartValue(1.0)
            op.setEndValue(0.0)
            op.setEasingCurve(QEasingCurve.OutCubic)
            self._opacity_anim = op
            self._height_anim.start()
            op.start()

    def _on_anim_finished(self) -> None:
        self._content.setGraphicsEffect(None)
        if self._expanded:
            self.setMaximumHeight(16777215)
        else:
            self.setVisible(False)
            self.setMaximumHeight(0)


class FluentInfoBar(CollapsibleSection):
    """Windows 11 WinUI 3 InfoBar banner with animated reveal and dismiss."""

    actionClicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(expanded=False, duration_ms=200, parent=parent)
        self._severity = "info"

        self._box = QFrame()
        lay = QHBoxLayout(self._box)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(10)

        self._icon = FluentIconLabel("info", size=16)
        lay.addWidget(self._icon)

        self._msg_lbl = QLabel("")
        self._msg_lbl.setWordWrap(True)
        lay.addWidget(self._msg_lbl, 1)

        self._action_btn = FluentButton("", variant="standard")
        self._action_btn.setVisible(False)
        self._action_btn.clicked.connect(self.actionClicked.emit)
        lay.addWidget(self._action_btn)

        self._close_btn = FluentButton("", variant="subtle", icon_name="close")
        self._close_btn.setFixedSize(28, 28)
        self._close_btn.clicked.connect(lambda: self.setExpanded(False))
        lay.addWidget(self._close_btn)

        wrap = QVBoxLayout(self.contentWidget())
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(self._box)

    def showMessage(
        self,
        message: str,
        severity: Literal["info", "success", "warning", "error"] = "info",
        action_text: str = "",
    ) -> None:
        self._severity = severity
        self._msg_lbl.setText(message)
        icon_map = {
            "info": "info",
            "success": "check",
            "warning": "info",
            "error": "close",
        }
        self._icon.setIconName(icon_map[severity])
        if action_text:
            self._action_btn.setText(action_text)
            self._action_btn.setVisible(True)
        else:
            self._action_btn.setVisible(False)
        self._refresh_style()
        self.setExpanded(True)

    def _refresh_style(self) -> None:
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]
        bg_map = {
            "info": p["info_bg"],
            "success": p["success_bg"],
            "warning": p["warning_bg"],
            "error": p["danger_bg"],
        }
        accent_map = {
            "info": p["accent"],
            "success": p["success"],
            "warning": p["warning"],
            "error": p["danger"],
        }
        bg = bg_map[self._severity]
        bd = accent_map[self._severity]
        self._box.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 8px; }}"
        )


class NavRailButton(QPushButton):
    """Windows 11 NavigationView item with vector icon, hover fade, and compact-mode support."""

    def __init__(self, icon_name: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(40)
        self._icon_name = icon_name
        self._label = label
        self._compact = False
        self._hover_t = 0.0
        self.setToolTip(label)
        self.setText("")

        self._hover_anim = QPropertyAnimation(self, b"hover_t", self)
        self._hover_anim.setDuration(120)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)

    def get_hover_t(self) -> float:
        return self._hover_t

    def set_hover_t(self, val: float) -> None:
        self._hover_t = val
        self.update()

    hover_t = Property(float, get_hover_t, set_hover_t)

    def setCompact(self, compact: bool) -> None:
        self._compact = compact
        self.update()

    def setLabel(self, label: str) -> None:
        self._label = label
        self.setToolTip(label)
        self.update()

    def enterEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        bg_rect = QRectF(self.rect().adjusted(4, 2, -4, -2))
        if self.isChecked():
            base = QColor(p["nav_active"])
            hover = QColor(p["nav_active"])
            bg = _lerp_color(base, hover, self._hover_t)
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(bg_rect, 6.0, 6.0)
        elif self._hover_t > 0.01:
            bg = QColor(p["nav_hover"])
            bg.setAlpha(int(255 * self._hover_t))
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(bg_rect, 6.0, 6.0)

        fg = QColor(p["text"] if self.isChecked() else p["text_sec"])
        icon_fg = QColor(p["accent"] if self.isChecked() else p["text_sec"])
        icon_rect = QRectF(17.0, (self.height() - 16.0) / 2.0, 16.0, 16.0)
        draw_fluent_icon(painter, self._icon_name, icon_rect, icon_fg, stroke_width=1.65)

        if not self._compact and self.width() > 95:
            painter.setPen(fg)
            font = QFont("Segoe UI Variable Text", 10)
            font.setWeight(QFont.DemiBold if self.isChecked() else QFont.Normal)
            painter.setFont(font)
            painter.drawText(
                QRectF(44.0, 0.0, self.width() - 52.0, float(self.height())),
                Qt.AlignVCenter | Qt.AlignLeft,
                self._label,
            )


class NavRail(QFrame):
    """Windows 11 NavigationView rail with animated sliding accent indicator and collapsible width."""

    def __init__(self, expanded_width: int = 222, compact_width: int = 60, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavRail")
        self._expanded_width = expanded_width
        self._compact_width = compact_width
        self._is_compact = False
        self._buttons: list[NavRailButton] = []

        self.setFixedWidth(expanded_width)

        self._pill_y = 0.0
        self._pill_h = 18.0
        self._pill_visible = False

        self._pill_y_anim = QPropertyAnimation(self, b"pill_y", self)
        self._pill_y_anim.setDuration(230)
        self._pill_y_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._width_anim = QPropertyAnimation(self, b"rail_width", self)
        self._width_anim.setDuration(220)
        self._width_anim.setEasingCurve(QEasingCurve.OutCubic)

    def get_pill_y(self) -> float:
        return self._pill_y

    def set_pill_y(self, val: float) -> None:
        self._pill_y = val
        self.update()

    pill_y = Property(float, get_pill_y, set_pill_y)

    def get_rail_width(self) -> int:
        return self.width()

    def set_rail_width(self, val: int) -> None:
        self.setFixedWidth(val)

    rail_width = Property(int, get_rail_width, set_rail_width)

    def registerButtons(self, buttons: list[NavRailButton]) -> None:
        self._buttons = buttons
        QTimer.singleShot(0, self.snapIndicator)

    def snapIndicator(self) -> None:
        for btn in self._buttons:
            if btn.isChecked():
                self._pill_y = float(btn.y()) + (btn.height() - self._pill_h) / 2.0
                self._pill_visible = True
                self.update()
                return

    def animateIndicatorTo(self, index: int) -> None:
        if not (0 <= index < len(self._buttons)):
            return
        btn = self._buttons[index]
        target_y = float(btn.y()) + (btn.height() - self._pill_h) / 2.0
        if not self._pill_visible:
            self._pill_y = target_y
            self._pill_visible = True
            self.update()
            return
        self._pill_y_anim.stop()
        self._pill_y_anim.setStartValue(self._pill_y)
        self._pill_y_anim.setEndValue(target_y)
        self._pill_y_anim.start()

    def toggleCompact(self) -> None:
        self._is_compact = not self._is_compact
        for btn in self._buttons:
            btn.setCompact(self._is_compact)
        self._width_anim.stop()
        self._width_anim.setStartValue(self.width())
        self._width_anim.setEndValue(self._compact_width if self._is_compact else self._expanded_width)
        self._width_anim.start()

    def isCompact(self) -> bool:
        return self._is_compact

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._pill_visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["accent"]))
        # Signature 3px Windows 11 floating indicator pill
        painter.drawRoundedRect(QRectF(14.0, self._pill_y, 3.2, self._pill_h), 1.6, 1.6)


class SlideFadeStackedWidget(QStackedWidget):
    """QStackedWidget with WinUI 3 entrance slide + fade-in page transitions."""

    def __init__(self, parent: QWidget | None = None, duration_ms: int = 210) -> None:
        super().__init__(parent)
        self._duration_ms = duration_ms
        self._group: QParallelAnimationGroup | None = None
        self._active_widget: QWidget | None = None

    def setCurrentIndex(self, index: int) -> None:
        if index == self.currentIndex():
            return

        # Clean up any in-flight animation cleanly
        if self._group and self._group.state() == QParallelAnimationGroup.Running:
            self._group.stop()
        if self._active_widget is not None:
            self._active_widget.setGraphicsEffect(None)
            self._active_widget.move(0, 0)
            self._active_widget = None

        super().setCurrentIndex(index)
        widget = self.currentWidget()
        if widget is None:
            return

        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)

        # Slide up gently by 14px like WinUI 3 EntranceNavigationTransitionInfo
        widget.move(0, 14)

        op_anim = QPropertyAnimation(effect, b"opacity", self)
        op_anim.setDuration(self._duration_ms)
        op_anim.setStartValue(0.0)
        op_anim.setEndValue(1.0)
        op_anim.setEasingCurve(QEasingCurve.OutCubic)

        pos_anim = QPropertyAnimation(widget, b"pos", self)
        pos_anim.setDuration(self._duration_ms)
        pos_anim.setStartValue(QPoint(0, 14))
        pos_anim.setEndValue(QPoint(0, 0))
        pos_anim.setEasingCurve(QEasingCurve.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(op_anim)
        group.addAnimation(pos_anim)

        def _cleanup() -> None:
            widget.setGraphicsEffect(None)
            widget.move(0, 0)
            self._active_widget = None

        group.finished.connect(_cleanup)
        self._active_widget = widget
        self._group = group
        group.start()


# Preserve backwards compatibility alias
FadeStackedWidget = SlideFadeStackedWidget


class FluentWindow(QMainWindow):
    """Base Windows 11 Fluent Window with theme switching and DWM Mica."""

    theme_changed = Signal(str)

    def __init__(self, title: str, theme: ThemeMode = "dark") -> None:
        super().__init__()
        self.theme_mode: ThemeMode = theme
        self.setWindowTitle(title)
        self.setWindowIcon(build_app_icon(theme))
        self.setObjectName("RootWindow")
        self.apply_theme(theme)

    def apply_theme(self, theme: ThemeMode) -> None:
        self.theme_mode = theme
        app = QApplication.instance()
        if app:
            app.setStyleSheet(build_qss(theme))
        self.setWindowIcon(build_app_icon(theme))
        apply_win11_dwm(self, theme)
        self.theme_changed.emit(theme)
        self.update()
