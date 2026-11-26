"""Shared Windows 11 Fluent Design System for StreamVault and StreamVault Setup."""

from __future__ import annotations

import ctypes
import sys
from typing import Literal

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QGraphicsOpacityEffect,
)

ThemeMode = Literal["dark", "light"]

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#1C1C1C",
        "nav_bg": "#1F1F1F",
        "card": "#282828",
        "card_alt": "#2F2F2F",
        "input_bg": "#242424",
        "border": "#383838",
        "border_strong": "#484848",
        "text": "#FFFFFF",
        "text_sec": "#B4B4B4",
        "text_muted": "#888888",
        "accent": "#60CDFF",
        "accent_hover": "#4CC2FF",
        "accent_pressed": "#38B2EE",
        "accent_text": "#000000",
        "btn_bg": "#333333",
        "btn_hover": "#3D3D3D",
        "btn_border": "#444444",
        "danger": "#FF6B6B",
        "success": "#6CCB5F",
        "warning": "#FCE100",
        "nav_hover": "#2C2C2C",
        "nav_active": "#333333",
    },
    "light": {
        "bg": "#F3F3F3",
        "nav_bg": "#EEEEEE",
        "card": "#FFFFFF",
        "card_alt": "#F9F9F9",
        "input_bg": "#FFFFFF",
        "border": "#E3E3E3",
        "border_strong": "#CCCCCC",
        "text": "#1A1A1A",
        "text_sec": "#5C5C5C",
        "text_muted": "#8A8A8A",
        "accent": "#0067C0",
        "accent_hover": "#005FB8",
        "accent_pressed": "#0053A0",
        "accent_text": "#FFFFFF",
        "btn_bg": "#FBFBFB",
        "btn_hover": "#F2F2F2",
        "btn_border": "#D8D8D8",
        "danger": "#C42B1C",
        "success": "#0F7B0F",
        "warning": "#9D5D00",
        "nav_hover": "#E6E6E6",
        "nav_active": "#E0E0E0",
    },
}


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
        font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QWidget {{
        color: {p['text']};
        font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
    }}
    QFrame#NavRail {{
        background-color: {p['nav_bg']};
        border-right: 1px solid {p['border']};
    }}
    QFrame#FluentCard {{
        background-color: {p['card']};
        border: 1px solid {p['border']};
        border-radius: 8px;
    }}
    QFrame#FluentCardAlt {{
        background-color: {p['card_alt']};
        border: 1px solid {p['border']};
        border-radius: 8px;
    }}
    QLabel#PageTitle {{
        font-size: 24px;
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
    QLineEdit, QPlainTextEdit {{
        background-color: {p['input_bg']};
        color: {p['text']};
        border: 1px solid {p['border_strong']};
        border-bottom: 2px solid {p['text_muted']};
        border-radius: 6px;
        padding: 7px 10px;
        font-size: 13px;
        selection-background-color: {p['accent']};
        selection-color: {p['accent_text']};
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
        min-height: 20px;
        font-size: 13px;
    }}
    QComboBox:hover {{
        background-color: {p['btn_hover']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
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
        border-radius: 6px;
        selection-background-color: {p['nav_active']};
        selection-color: {p['text']};
        padding: 4px;
        outline: 0;
    }}
    QPushButton#FluentButton {{
        background-color: {p['btn_bg']};
        color: {p['text']};
        border: 1px solid {p['btn_border']};
        border-radius: 6px;
        padding: 7px 16px;
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#FluentButton:hover {{
        background-color: {p['btn_hover']};
    }}
    QPushButton#FluentButton:disabled {{
        color: {p['text_muted']};
        border-color: {p['border']};
    }}
    QPushButton#AccentButton {{
        background-color: {p['accent']};
        color: {p['accent_text']};
        border: none;
        border-radius: 6px;
        padding: 8px 18px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#AccentButton:hover {{
        background-color: {p['accent_hover']};
    }}
    QPushButton#AccentButton:pressed {{
        background-color: {p['accent_pressed']};
    }}
    QPushButton#AccentButton:disabled {{
        background-color: {p['border']};
        color: {p['text_muted']};
    }}
    QPushButton#DangerButton {{
        background-color: transparent;
        color: {p['danger']};
        border: 1px solid {p['danger']};
        border-radius: 6px;
        padding: 7px 16px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#DangerButton:hover {{
        background-color: {p['danger']};
        color: #FFFFFF;
    }}
    QProgressBar {{
        background-color: {p['border']};
        border: none;
        border-radius: 3px;
        height: 6px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {p['accent']};
        border-radius: 3px;
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {p['border_strong']};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {p['accent']};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {p['accent']};
        border: 3px solid {p['card']};
        width: 16px;
        height: 16px;
        margin: -7px 0;
        border-radius: 10px;
    }}
    QCheckBox {{
        spacing: 8px;
        font-size: 13px;
    }}
    QCheckBox::indicator {{
        width: 18px;
        height: 18px;
        border-radius: 4px;
        border: 1px solid {p['border_strong']};
        background-color: {p['input_bg']};
    }}
    QCheckBox::indicator:checked {{
        background-color: {p['accent']};
        border-color: {p['accent']};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {p['border_strong']};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    """


class FluentCard(QFrame):
    """Windows 11 rounded card container."""

    def __init__(self, parent: QWidget | None = None, alt: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("FluentCardAlt" if alt else "FluentCard")


class FluentButton(QPushButton):
    """Windows 11 styled button ('standard', 'accent', or 'danger')."""

    def __init__(
        self,
        text: str = "",
        variant: Literal["standard", "accent", "danger"] = "standard",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setVariant(variant)

    def setVariant(self, variant: Literal["standard", "accent", "danger"]) -> None:
        name = {
            "standard": "FluentButton",
            "accent": "AccentButton",
            "danger": "DangerButton",
        }[variant]
        self.setObjectName(name)
        self.style().unpolish(self)
        self.style().polish(self)


class FluentToggle(QCheckBox):
    """Animated Windows 11 pill toggle switch."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 22)
        self._knob_pos = 23.0 if checked else 3.0
        self._anim = QPropertyAnimation(self, b"knob_pos", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def get_knob_pos(self) -> float:
        return self._knob_pos

    def set_knob_pos(self, value: float) -> None:
        self._knob_pos = value
        self.update()

    knob_pos = Property(float, get_knob_pos, set_knob_pos)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._knob_pos)
        self._anim.setEndValue(23.0 if checked else 3.0)
        self._anim.start()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        rect = QRect(0, 0, self.width(), self.height())
        if self.isChecked():
            bg = QColor(p["accent"])
            knob = QColor(p["accent_text"])
            border = bg
        else:
            bg = QColor(p["input_bg"])
            knob = QColor(p["text_sec"])
            border = QColor(p["border_strong"])

        painter.setPen(QPen(border, 1.2))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)

        painter.setPen(Qt.NoPen)
        painter.setBrush(knob)
        painter.drawEllipse(int(self._knob_pos), 4, 14, 14)


class NavRailButton(QPushButton):
    """Windows 11 NavigationView item with left accent indicator pill."""

    def __init__(self, icon_text: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(40)
        self._icon_text = icon_text
        self._label = label
        self.setText(f"  {icon_text}    {label}")
        self.setStyleSheet("text-align: left; padding-left: 12px; border: none; border-radius: 6px;")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        theme = getattr(self.window(), "theme_mode", "dark")
        p = PALETTES[theme]

        if self.isChecked():
            painter.setBrush(QColor(p["nav_active"]))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(self.rect().adjusted(4, 2, -4, -2), 6, 6)
            # Signature Windows 11 3px accent indicator pill
            painter.setBrush(QColor(p["accent"]))
            painter.drawRoundedRect(QRect(4, 10, 3, 20), 2, 2)
        elif self.underMouse():
            painter.setBrush(QColor(p["nav_hover"]))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(self.rect().adjusted(4, 2, -4, -2), 6, 6)

        painter.setPen(QColor(p["text"] if self.isChecked() else p["text_sec"]))
        font = QFont("Segoe UI Variable", 10)
        font.setWeight(QFont.DemiBold if self.isChecked() else QFont.Normal)
        painter.setFont(font)
        painter.drawText(self.rect().adjusted(18, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, f"{self._icon_text}   {self._label}")


class FadeStackedWidget(QStackedWidget):
    """QStackedWidget with smooth fade-in page transitions."""

    def __init__(self, parent: QWidget | None = None, duration_ms: int = 180) -> None:
        super().__init__(parent)
        self._duration_ms = duration_ms
        self._anim: QPropertyAnimation | None = None

    def setCurrentIndex(self, index: int) -> None:
        if index == self.currentIndex():
            return
        super().setCurrentIndex(index)
        widget = self.currentWidget()
        if widget is None:
            return
        effect = widget.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(self._duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: widget.setGraphicsEffect(None))
        self._anim = anim
        anim.start()


class FluentWindow(QMainWindow):
    """Base Windows 11 Fluent Window with theme switching and DWM Mica."""

    theme_changed = Signal(str)

    def __init__(self, title: str, theme: ThemeMode = "dark") -> None:
        super().__init__()
        self.theme_mode: ThemeMode = theme
        self.setWindowTitle(title)
        self.setObjectName("RootWindow")
        self.apply_theme(theme)

    def apply_theme(self, theme: ThemeMode) -> None:
        self.theme_mode = theme
        app = QApplication.instance()
        if app:
            app.setStyleSheet(build_qss(theme))
        apply_win11_dwm(self, theme)
        self.theme_changed.emit(theme)
        self.update()
