from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCursor, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.downloader import MediaPreview
from ui.fluent import (
    PALETTES,
    CardDivider,
    FluentButton,
    FluentCard,
    FluentCheckBox,
)


def _fmt_dur(seconds: int) -> str:
    if seconds <= 0:
        return ""
    mins, secs = divmod(seconds, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


class AutoDetectDialog(QDialog):
    """Topmost 420x320 corner popup shown when a Spotify or YouTube link/playlist is auto-detected."""

    WINDOW_W = 420
    WINDOW_H = 320

    def __init__(
        self,
        preview: MediaPreview,
        url: str,
        origin_label: str,
        settings_tier: str,
        thumb_bytes: bytes | None = None,
        theme_mode: str = "dark",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.preview = preview
        self.detected_url = url
        self.origin_label = origin_label
        self.settings_tier = settings_tier
        self.theme_mode = theme_mode
        self._checks: list[tuple[int, FluentCheckBox, QWidget, str]] = []
        self._positioned = False

        src_name = "Spotify" if preview.source == "spotify" else "YouTube"
        self.setWindowTitle(f"StreamVault · {src_name}")
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowStaysOnTopHint
            | Qt.WindowCloseButtonHint
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowModality(Qt.NonModal)
        self.setFixedSize(self.WINDOW_W, self.WINDOW_H)

        p = PALETTES.get(theme_mode, PALETTES["dark"])
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p['bg']};
                color: {p['text']};
            }}
            QLabel {{
                color: {p['text']};
                background: transparent;
            }}
            QLabel#MutedLabel {{
                color: {p['text_muted']};
                font-size: 11px;
            }}
            QLabel#SectionTitle {{
                font-size: 12px;
                font-weight: 600;
            }}
            QLineEdit {{
                background-color: {p['input_bg']};
                color: {p['text']};
                border: 1px solid {p['border_strong']};
                border-radius: 5px;
                padding: 3px 8px;
                font-size: 11px;
            }}
            QScrollArea {{
                background-color: {p['input_bg']};
                border: 1px solid {p['border']};
                border-radius: 6px;
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        # Compact Top Header
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(6)
        hdr = QLabel(f"Detected {src_name} ({origin_label})")
        hdr.setStyleSheet("font-size: 13px; font-weight: 700;")
        hdr_row.addWidget(hdr, 1)
        tier_lbl = QLabel("Default" if settings_tier == "default" else "Advanced")
        tier_lbl.setObjectName("MutedLabel")
        hdr_row.addWidget(tier_lbl)
        root.addLayout(hdr_row)

        # Compact Info Card
        info_card = FluentCard(alt=False)
        info_lay = QHBoxLayout(info_card)
        info_lay.setContentsMargins(10, 8, 10, 8)
        info_lay.setSpacing(10)

        thumb_lbl = QLabel()
        thumb_lbl.setFixedSize(64, 48)
        thumb_lbl.setAlignment(Qt.AlignCenter)
        thumb_lbl.setStyleSheet(f"border-radius: 5px; background: {p['input_bg']}; font-size: 10px;")
        if thumb_bytes:
            pix = QPixmap()
            if pix.loadFromData(thumb_bytes):
                thumb_lbl.setPixmap(
                    pix.scaled(64, 48, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                )
            else:
                thumb_lbl.setText(src_name)
        else:
            thumb_lbl.setText(src_name)
        info_lay.addWidget(thumb_lbl)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)

        meta_parts = [src_name]
        if preview.is_playlist:
            meta_parts.append(f"Playlist · {preview.item_count} items")
        else:
            meta_parts.append("Track" if preview.source == "spotify" else "Video")
            dur = _fmt_dur(preview.duration_sec)
            if dur:
                meta_parts.append(dur)
        kicker = QLabel(" · ".join(meta_parts))
        kicker.setObjectName("MutedLabel")
        meta_col.addWidget(kicker)

        title_lbl = QLabel(preview.title)
        title_lbl.setObjectName("SectionTitle")
        title_lbl.setWordWrap(True)
        title_lbl.setMaximumHeight(34)
        meta_col.addWidget(title_lbl)

        sub_lbl = QLabel(preview.subtitle)
        sub_lbl.setObjectName("MutedLabel")
        sub_lbl.setMaximumHeight(16)
        meta_col.addWidget(sub_lbl)

        info_lay.addLayout(meta_col, 1)
        root.addWidget(info_card)

        # Playlist song picker OR single-item details
        if preview.is_playlist and preview.entries:
            pl_card = FluentCard(alt=False)
            pl_lay = QVBoxLayout(pl_card)
            pl_lay.setContentsMargins(10, 8, 10, 8)
            pl_lay.setSpacing(5)

            top_bar = QHBoxLayout()
            top_bar.setSpacing(6)
            pl_hdr = QLabel("Choose Songs")
            pl_hdr.setObjectName("SectionTitle")
            self.count_lbl = QLabel("")
            self.count_lbl.setObjectName("MutedLabel")
            btn_all = FluentButton("All", variant="subtle")
            btn_all.setMinimumHeight(22)
            btn_all.clicked.connect(lambda: self._set_all(True))
            btn_none = FluentButton("None", variant="subtle")
            btn_none.setMinimumHeight(22)
            btn_none.clicked.connect(lambda: self._set_all(False))
            top_bar.addWidget(pl_hdr)
            top_bar.addWidget(self.count_lbl)
            top_bar.addStretch(1)
            top_bar.addWidget(btn_all)
            top_bar.addWidget(btn_none)
            pl_lay.addLayout(top_bar)

            if len(preview.entries) > 6:
                self.filter_input = QLineEdit()
                self.filter_input.setFixedHeight(22)
                self.filter_input.setPlaceholderText("Filter songs...")
                self.filter_input.textChanged.connect(self._apply_filter)
                pl_lay.addWidget(self.filter_input)

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            host = QWidget()
            host_lay = QVBoxLayout(host)
            host_lay.setContentsMargins(4, 4, 6, 4)
            host_lay.setSpacing(2)

            for entry in preview.entries:
                row_w = QWidget()
                row_lay = QHBoxLayout(row_w)
                row_lay.setContentsMargins(2, 1, 2, 1)
                row_lay.setSpacing(6)
                text = f"#{entry.index} {entry.title}"
                if entry.subtitle:
                    text += f" — {entry.subtitle}"
                cb = FluentCheckBox(text, checked=True, parent=row_w)
                cb.setMinimumHeight(22)
                cb.toggled.connect(lambda _c: self._update_count())
                row_lay.addWidget(cb, 1)
                dur_str = _fmt_dur(entry.duration_sec)
                if dur_str:
                    d_lbl = QLabel(dur_str)
                    d_lbl.setObjectName("MutedLabel")
                    row_lay.addWidget(d_lbl)
                host_lay.addWidget(row_w)
                self._checks.append((entry.index, cb, row_w, text.lower()))

            host_lay.addStretch(1)
            scroll.setWidget(host)
            pl_lay.addWidget(scroll, 1)
            root.addWidget(pl_card, 1)
        else:
            self.count_lbl = None
            detail_card = FluentCard(alt=True)
            detail_lay = QVBoxLayout(detail_card)
            detail_lay.setContentsMargins(10, 8, 10, 8)
            detail_lay.setSpacing(4)
            preset_desc = (
                "Balanced Default preset (1080p MP4 / 320 kbps MP3, CRF 23, cover & tags)"
                if settings_tier == "default"
                else "Using your Advanced custom download settings"
            )
            preset_lbl = QLabel(preset_desc)
            preset_lbl.setObjectName("MutedLabel")
            preset_lbl.setWordWrap(True)
            url_lbl = QLabel(url)
            url_lbl.setObjectName("MutedLabel")
            url_lbl.setWordWrap(True)
            detail_lay.addWidget(preset_lbl)
            detail_lay.addWidget(url_lbl)
            detail_lay.addStretch(1)
            root.addWidget(detail_card, 1)

        root.addWidget(CardDivider())

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)
        self.btn_cancel = FluentButton("Cancel", variant="standard", icon_name="close")
        self.btn_cancel.setMinimumHeight(30)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_confirm = FluentButton("Confirm Download", variant="accent", icon_name="download")
        self.btn_confirm.setMinimumHeight(30)
        self.btn_confirm.setMinimumWidth(145)
        self.btn_confirm.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_confirm)
        root.addLayout(btn_row)

        self._update_count()
        self._move_to_corner()

    def _move_to_corner(self) -> None:
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        frame = self.frameGeometry()
        w = max(self.WINDOW_W, frame.width())
        h = max(self.WINDOW_H, frame.height())
        margin = 16
        x = avail.x() + avail.width() - w - margin
        y = avail.y() + avail.height() - h - margin
        target_x = max(avail.x(), x)
        target_y = max(avail.y(), y)
        self.move(target_x, target_y)
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                user32.SetWindowPos.argtypes = [
                    wintypes.HWND,
                    wintypes.HWND,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_uint,
                ]
                user32.SetWindowPos.restype = wintypes.BOOL
                hwnd = int(self.winId())
                # HWND_TOPMOST = -1; SWP_NOSIZE (0x0001) | SWP_NOMOVE (0x0002) | SWP_NOACTIVATE (0x0010) | SWP_SHOWWINDOW (0x0040)
                user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
            except Exception:
                pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._positioned:
            self._positioned = True
            self._move_to_corner()
            QTimer.singleShot(0, self._move_to_corner)

    def _set_all(self, checked: bool) -> None:
        for _, cb, _, _ in self._checks:
            cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(False)
        self._update_count()

    def _apply_filter(self, query: str) -> None:
        q = (query or "").strip().lower()
        for _, _, row_w, hay in self._checks:
            row_w.setVisible((not q) or (q in hay))

    def _update_count(self) -> None:
        if not self._checks:
            self.btn_confirm.setEnabled(True)
            return
        sel = sum(1 for _, cb, _, _ in self._checks if cb.isChecked())
        total = len(self._checks)
        if self.count_lbl is not None:
            self.count_lbl.setText(f"{sel}/{total}")
        self.btn_confirm.setEnabled(sel > 0)

    def selected_indices(self) -> list[int]:
        if not self._checks:
            return []
        return [idx for idx, cb, _, _ in self._checks if cb.isChecked()]
