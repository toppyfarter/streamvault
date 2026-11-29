"""StreamVault — Windows 11 Spotify & YouTube Downloader."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import requests
from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    Qt,
    QThread,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.config import (
    APP_NAME,
    APP_VERSION,
    AppConfig,
    find_binary,
    get_app_dir,
    get_default_install_dir,
)
from core.downloader import DownloadCancelled, MediaPreview, download_media, inspect_url
from core.spotify_resolver import is_spotify_url
from ui.fluent import (
    PALETTES,
    CardDivider,
    CollapsibleSection,
    FluentButton,
    FluentCard,
    FluentIconLabel,
    FluentInfoBar,
    FluentProgressBar,
    FluentSegmentedControl,
    FluentSlider,
    FluentSpinner,
    FluentToggle,
    FluentWindow,
    NavRail,
    NavRailButton,
    SlideFadeStackedWidget,
)

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _open_local_path(path: Path) -> None:
    if hasattr(os, "startfile"):
        os.startfile(str(path))
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _rounded_pixmap(source: QPixmap, width: int, height: int, radius: float = 6.0) -> QPixmap:
    scaled = source.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x_off = max(0, (scaled.width() - width) // 2)
    y_off = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x_off, y_off, width, height)

    out = QPixmap(width, height)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(0, 0, width, height, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return out


def _format_duration(seconds: int) -> str:
    if seconds <= 0:
        return ""
    mins, secs = divmod(seconds, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def _format_file_size(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{size} B"
        size /= 1024.0
    return ""


class InspectWorker(QObject):
    finished = Signal(object, object)  # (MediaPreview | None, thumbnail_bytes | None)
    failed = Signal(str)

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url = url

    def run(self) -> None:
        try:
            preview = inspect_url(self.url)
            thumb_bytes = None
            if preview.thumbnail_url:
                try:
                    r = requests.get(preview.thumbnail_url, timeout=8)
                    if r.ok:
                        thumb_bytes = r.content
                except Exception:
                    pass
            self.finished.emit(preview, thumb_bytes)
        except Exception as exc:
            self.failed.emit(str(exc))


class DownloadWorker(QObject):
    progress = Signal(float, str, str, str)
    log = Signal(str)
    finished = Signal(list)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, url: str, cfg: AppConfig, cancel_event: threading.Event) -> None:
        super().__init__()
        self.url = url
        self.cfg = cfg
        self.cancel_event = cancel_event

    def run(self) -> None:
        try:
            files = download_media(
                self.url,
                self.cfg,
                on_progress=lambda p, s, sp, e: self.progress.emit(p, s, sp, e),
                on_log=lambda msg: self.log.emit(msg),
                cancel_event=self.cancel_event,
            )
            self.finished.emit([str(f) for f in files])
        except DownloadCancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class StreamVaultApp(FluentWindow):
    def __init__(self) -> None:
        self.cfg = AppConfig.load()
        super().__init__(f"{APP_NAME} — Spotify & YouTube Downloader", theme=self.cfg.theme)
        self.setMinimumSize(960, 680)
        self.resize(1060, 760)

        self._inspect_thread: QThread | None = None
        self._dl_thread: QThread | None = None
        self._cancel_event = threading.Event()
        self._history_cards: list[QWidget] = []
        self._active_item_anims: list[QParallelAnimationGroup] = []

        self._build_ui()
        self._sync_from_config()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.nav_rail.snapIndicator()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Left Windows 11 NavigationView Rail
        self.nav_rail = NavRail(expanded_width=222, compact_width=60)
        nav_layout = QVBoxLayout(self.nav_rail)
        nav_layout.setContentsMargins(8, 12, 8, 14)
        nav_layout.setSpacing(4)

        # Top Hamburger + Brand Header
        top_row = QHBoxLayout()
        top_row.setContentsMargins(4, 2, 4, 10)
        top_row.setSpacing(8)

        self.btn_nav_toggle = FluentButton("", variant="subtle", icon_name="menu")
        self.btn_nav_toggle.setFixedSize(36, 34)
        self.btn_nav_toggle.setToolTip("Toggle Navigation Pane")
        self.btn_nav_toggle.clicked.connect(self._toggle_nav_rail)
        top_row.addWidget(self.btn_nav_toggle)

        self.brand_wrap = QWidget()
        brand_col = QVBoxLayout(self.brand_wrap)
        brand_col.setContentsMargins(0, 0, 0, 0)
        brand_col.setSpacing(0)
        brand_title = QLabel(APP_NAME)
        brand_title.setStyleSheet("font-size: 16px; font-weight: 700;")
        brand_sub = QLabel(f"v{APP_VERSION}")
        brand_sub.setObjectName("MutedLabel")
        brand_col.addWidget(brand_title)
        brand_col.addWidget(brand_sub)
        top_row.addWidget(self.brand_wrap, 1)

        nav_layout.addLayout(top_row)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        self.btn_nav_download = NavRailButton("download", "Downloader")
        self.btn_nav_history = NavRailButton("history", "History")
        self.btn_nav_settings = NavRailButton("settings", "Settings")

        nav_buttons = [self.btn_nav_download, self.btn_nav_history, self.btn_nav_settings]
        for idx, btn in enumerate(nav_buttons):
            self.nav_group.addButton(btn, idx)
            nav_layout.addWidget(btn)

        self.btn_nav_download.setChecked(True)
        self.nav_rail.registerButtons(nav_buttons)
        nav_layout.addStretch(1)

        # Dependency status card at bottom of nav rail
        self.dep_card = FluentCard(alt=True)
        dep_lay = QVBoxLayout(self.dep_card)
        dep_lay.setContentsMargins(12, 10, 12, 10)
        dep_lay.setSpacing(2)
        dep_hdr = QLabel("Engine Status")
        dep_hdr.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.dep_status_lbl = QLabel()
        self.dep_status_lbl.setWordWrap(True)
        self.dep_status_lbl.setObjectName("MutedLabel")
        dep_lay.addWidget(dep_hdr)
        dep_lay.addWidget(self.dep_status_lbl)
        nav_layout.addWidget(self.dep_card)

        root_layout.addWidget(self.nav_rail)

        # Windows 11 Inset Content Viewport
        viewport = QFrame()
        viewport.setObjectName("ContentViewport")
        vp_layout = QVBoxLayout(viewport)
        vp_layout.setContentsMargins(0, 0, 0, 0)
        vp_layout.setSpacing(0)

        self.pages = SlideFadeStackedWidget(duration_ms=220)
        vp_layout.addWidget(self.pages, 1)

        self.pages.addWidget(self._build_download_page())
        self.pages.addWidget(self._build_history_page())
        self.pages.addWidget(self._build_settings_page())

        root_layout.addWidget(viewport, 1)

        self.nav_group.idClicked.connect(self._on_nav_clicked)
        self._refresh_dep_status()

    def _toggle_nav_rail(self) -> None:
        self.nav_rail.toggleCompact()
        compact = self.nav_rail.isCompact()
        self.brand_wrap.setVisible(not compact)
        self.dep_card.setVisible(not compact)
        self.nav_rail.snapIndicator()

    def _on_nav_clicked(self, idx: int) -> None:
        self.nav_rail.animateIndicatorTo(idx)
        self.pages.setCurrentIndex(idx)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _build_download_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 28)
        layout.setSpacing(14)

        # Page Header
        header_row = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(3)
        title = QLabel("Download Media")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Paste any YouTube video or playlist, or Spotify track, album, or playlist URL.")
        subtitle.setObjectName("MutedLabel")
        header_text.addWidget(title)
        header_text.addWidget(subtitle)
        header_row.addLayout(header_text, 1)
        layout.addLayout(header_row)

        # 1. URL Input Card
        url_card = FluentCard()
        url_lay = QVBoxLayout(url_card)
        url_lay.setContentsMargins(16, 16, 16, 16)
        url_lay.setSpacing(10)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        url_row.addWidget(FluentIconLabel("link", size=17, accent=True))
        self.url_input = QLineEdit()
        self.url_input.setClearButtonEnabled(True)
        self.url_input.setPlaceholderText("https://www.youtube.com/watch?v=... or https://open.spotify.com/track/...")
        self.url_input.textChanged.connect(self._on_url_changed)
        self.url_input.returnPressed.connect(self._fetch_info)

        self.btn_paste = FluentButton("Paste", icon_name="paste")
        self.btn_paste.clicked.connect(self._paste_url)
        self.btn_fetch = FluentButton("Fetch Info", icon_name="search")
        self.btn_fetch.clicked.connect(self._fetch_info)
        self.inspect_spinner = FluentSpinner(18)
        self.inspect_spinner.setVisible(False)

        url_row.addWidget(self.url_input, 1)
        url_row.addWidget(self.inspect_spinner)
        url_row.addWidget(self.btn_paste)
        url_row.addWidget(self.btn_fetch)
        url_lay.addLayout(url_row)

        # Animated Collapsible Preview Drawer
        self.preview_section = CollapsibleSection(expanded=False, duration_ms=240)
        prev_container = self.preview_section.contentWidget()
        prev_outer = QVBoxLayout(prev_container)
        prev_outer.setContentsMargins(0, 4, 0, 0)
        prev_outer.setSpacing(10)
        prev_outer.addWidget(CardDivider())

        prev_lay = QHBoxLayout()
        prev_lay.setContentsMargins(2, 4, 2, 2)
        prev_lay.setSpacing(14)

        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(120, 68)
        self.thumb_label.setAlignment(Qt.AlignCenter)
        self.thumb_label.setStyleSheet("border-radius: 6px; background: #141414;")
        prev_lay.addWidget(self.thumb_label)

        prev_text = QVBoxLayout()
        prev_text.setSpacing(4)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        self.source_badge = QLabel("YOUTUBE")
        self.source_badge.setFixedWidth(78)
        self.source_badge.setAlignment(Qt.AlignCenter)
        self.prev_meta_badge = QLabel("")
        self.prev_meta_badge.setObjectName("PillBadge")
        self.prev_meta_badge.setVisible(False)
        badge_row.addWidget(self.source_badge)
        badge_row.addWidget(self.prev_meta_badge)
        badge_row.addStretch(1)

        self.prev_title = QLabel("Title")
        self.prev_title.setObjectName("SectionTitle")
        self.prev_title.setWordWrap(True)
        self.prev_sub = QLabel("Subtitle")
        self.prev_sub.setObjectName("MutedLabel")

        prev_text.addLayout(badge_row)
        prev_text.addWidget(self.prev_title)
        prev_text.addWidget(self.prev_sub)
        prev_lay.addLayout(prev_text, 1)
        prev_outer.addLayout(prev_lay)

        url_lay.addWidget(self.preview_section)
        layout.addWidget(url_card)

        # 2. Format & Quality Card
        fmt_card = FluentCard()
        fmt_lay = QVBoxLayout(fmt_card)
        fmt_lay.setContentsMargins(16, 16, 16, 16)
        fmt_lay.setSpacing(12)

        fmt_hdr_row = QHBoxLayout()
        fmt_hdr_row.setSpacing(8)
        fmt_hdr_row.addWidget(FluentIconLabel("sliders", size=16, accent=True))
        fmt_header = QLabel("Format & Quality")
        fmt_header.setObjectName("SectionTitle")
        fmt_hdr_row.addWidget(fmt_header)
        fmt_hdr_row.addStretch(1)
        fmt_lay.addLayout(fmt_hdr_row)

        fmt_grid = QGridLayout()
        fmt_grid.setHorizontalSpacing(18)
        fmt_grid.setVerticalSpacing(6)

        lbl_mode = QLabel("Download Mode")
        lbl_mode.setObjectName("MutedLabel")
        lbl_type = QLabel("File Type")
        lbl_type.setObjectName("MutedLabel")
        lbl_qual = QLabel("Quality")
        lbl_qual.setObjectName("MutedLabel")

        fmt_grid.addWidget(lbl_mode, 0, 0)
        fmt_grid.addWidget(lbl_type, 0, 1)
        fmt_grid.addWidget(lbl_qual, 0, 2)

        self.mode_control = FluentSegmentedControl()
        self.mode_control.addItem("Video + Audio", "video", icon_name="video")
        self.mode_control.addItem("Audio Only", "audio", icon_name="audio")
        self.mode_control.currentIndexChanged.connect(self._on_mode_changed)
        fmt_grid.addWidget(self.mode_control, 1, 0)

        self.filetype_combo = QComboBox()
        self.filetype_combo.currentIndexChanged.connect(self._save_ui_to_config)
        fmt_grid.addWidget(self.filetype_combo, 1, 1)

        self.quality_combo = QComboBox()
        self.quality_combo.currentIndexChanged.connect(self._save_ui_to_config)
        fmt_grid.addWidget(self.quality_combo, 1, 2)

        fmt_grid.setColumnStretch(0, 4)
        fmt_grid.setColumnStretch(1, 2)
        fmt_grid.setColumnStretch(2, 3)
        fmt_lay.addLayout(fmt_grid)

        layout.addWidget(fmt_card)

        # 3. Advanced Options Card
        adv_card = FluentCard()
        adv_lay = QVBoxLayout(adv_card)
        adv_lay.setContentsMargins(16, 16, 16, 16)
        adv_lay.setSpacing(12)

        adv_header = QLabel("Advanced Options")
        adv_header.setObjectName("SectionTitle")
        adv_lay.addWidget(adv_header)

        # Collapsible Video-only Encoding Controls
        self.video_adv_section = CollapsibleSection(expanded=True, duration_ms=220)
        vadv_lay = QVBoxLayout(self.video_adv_section.contentWidget())
        vadv_lay.setContentsMargins(0, 0, 0, 0)
        vadv_lay.setSpacing(12)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)

        lbl_codec = QLabel("Video Codec")
        lbl_codec.setObjectName("MutedLabel")
        grid.addWidget(lbl_codec, 0, 0)

        self.codec_combo = QComboBox()
        self.codec_combo.addItem("Automatic (Fastest)", "auto")
        self.codec_combo.addItem("H.264 (AVC — Max Compatibility)", "h264")
        self.codec_combo.addItem("H.265 (HEVC — Smaller Size)", "h265")
        self.codec_combo.currentIndexChanged.connect(self._save_ui_to_config)
        grid.addWidget(self.codec_combo, 1, 0)

        comp_label_row = QHBoxLayout()
        lbl_comp = QLabel("File Compression (Size vs Quality)")
        lbl_comp.setObjectName("MutedLabel")
        comp_label_row.addWidget(lbl_comp)
        self.comp_value_lbl = QLabel("Balanced (CRF 23)")
        self.comp_value_lbl.setObjectName("PillBadge")
        comp_label_row.addStretch(1)
        comp_label_row.addWidget(self.comp_value_lbl)
        grid.addLayout(comp_label_row, 0, 1)

        self.comp_slider = FluentSlider(Qt.Horizontal)
        self.comp_slider.setRange(16, 34)
        self.comp_slider.setValue(23)
        self.comp_slider.valueChanged.connect(self._on_compression_changed)
        grid.addWidget(self.comp_slider, 1, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        vadv_lay.addLayout(grid)
        vadv_lay.addWidget(CardDivider())
        adv_lay.addWidget(self.video_adv_section)

        # Download Path Row
        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        path_row.addWidget(FluentIconLabel("folder", size=16, muted=True))
        path_lbl = QLabel("Save To")
        path_lbl.setObjectName("MutedLabel")
        path_row.addWidget(path_lbl)
        self.path_input = QLineEdit()
        self.path_input.setReadOnly(True)
        self.btn_browse = FluentButton("Browse...", icon_name="folder")
        self.btn_browse.clicked.connect(self._browse_folder)
        self.btn_open_dir = FluentButton("Open Folder", icon_name="external")
        self.btn_open_dir.clicked.connect(self._open_download_dir)
        path_row.addWidget(self.path_input, 1)
        path_row.addWidget(self.btn_browse)
        path_row.addWidget(self.btn_open_dir)
        adv_lay.addLayout(path_row)

        adv_lay.addWidget(CardDivider())

        # Toggles 2x2 Grid
        toggles_grid = QGridLayout()
        toggles_grid.setHorizontalSpacing(28)
        toggles_grid.setVerticalSpacing(10)
        self.tog_thumb = self._make_grid_toggle("Embed Thumbnail", True, toggles_grid, 0, 0)
        self.tog_meta = self._make_grid_toggle("Embed Metadata", True, toggles_grid, 0, 1)
        self.tog_playlist = self._make_grid_toggle("Download Playlists", True, toggles_grid, 1, 0)
        self.tog_subs = self._make_grid_toggle("Subtitles (EN)", False, toggles_grid, 1, 1)
        toggles_grid.setColumnStretch(0, 1)
        toggles_grid.setColumnStretch(1, 1)
        adv_lay.addLayout(toggles_grid)

        layout.addWidget(adv_card)

        # 4. Action & Progress Card
        prog_card = FluentCard()
        prog_lay = QVBoxLayout(prog_card)
        prog_lay.setContentsMargins(16, 16, 16, 16)
        prog_lay.setSpacing(12)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.dl_spinner = FluentSpinner(18)
        self.dl_spinner.setVisible(False)
        btn_row.addWidget(self.dl_spinner)

        self.status_lbl = QLabel("Ready to download")
        self.status_lbl.setObjectName("SectionTitle")
        self.speed_eta_lbl = QLabel("")
        self.speed_eta_lbl.setObjectName("MutedLabel")
        btn_row.addWidget(self.status_lbl, 1)
        btn_row.addWidget(self.speed_eta_lbl)

        self.btn_cancel = FluentButton("Cancel", variant="danger", icon_name="close")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_download)
        self.btn_download = FluentButton("Download", variant="accent", icon_name="download")
        self.btn_download.setMinimumWidth(148)
        self.btn_download.setMinimumHeight(38)
        self.btn_download.clicked.connect(self._start_download)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_download)
        prog_lay.addLayout(btn_row)

        self.progress_bar = FluentProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        prog_lay.addWidget(self.progress_bar)

        # Animated InfoBar for completion / errors
        self.info_bar = FluentInfoBar()
        self.info_bar.actionClicked.connect(self._open_download_dir)
        prog_lay.addWidget(self.info_bar)

        # Collapsible Activity Log Drawer
        log_hdr_row = QHBoxLayout()
        self.btn_toggle_log = FluentButton("Activity Log", variant="subtle", icon_name="chevron_down")
        self.btn_toggle_log.clicked.connect(self._toggle_log_drawer)
        log_hdr_row.addWidget(self.btn_toggle_log)
        log_hdr_row.addStretch(1)
        prog_lay.addLayout(log_hdr_row)

        self.log_section = CollapsibleSection(expanded=False, duration_ms=200)
        log_inner_lay = QVBoxLayout(self.log_section.contentWidget())
        log_inner_lay.setContentsMargins(0, 4, 0, 0)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setFixedHeight(104)
        self.log_box.setPlaceholderText("Activity log will appear here...")
        log_inner_lay.addWidget(self.log_box)
        prog_lay.addWidget(self.log_section)

        layout.addWidget(prog_card)
        layout.addStretch(1)
        return self._wrap_scroll(page)

    def _toggle_log_drawer(self) -> None:
        expanding = not self.log_section.isExpanded()
        self.log_section.setExpanded(expanding)
        self.btn_toggle_log.setIconName("chevron_up" if expanding else "chevron_down")

    def _make_grid_toggle(
        self,
        label: str,
        checked: bool,
        grid: QGridLayout,
        row: int,
        col: int,
    ) -> FluentToggle:
        wrap = QHBoxLayout()
        wrap.setContentsMargins(4, 2, 4, 2)
        wrap.setSpacing(10)
        lbl = QLabel(label)
        tog = FluentToggle(checked=checked)
        tog.toggled.connect(self._save_ui_to_config)
        wrap.addWidget(lbl, 1)
        wrap.addWidget(tog)
        grid.addLayout(wrap, row, col)
        return tog

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 28)
        layout.setSpacing(16)

        header_row = QHBoxLayout()
        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(3)
        title = QLabel("Download History")
        title.setObjectName("PageTitle")
        sub = QLabel("Files downloaded during this session.")
        sub.setObjectName("MutedLabel")
        hdr_text.addWidget(title)
        hdr_text.addWidget(sub)
        header_row.addLayout(hdr_text, 1)

        self.btn_clear_history = FluentButton("Clear", variant="subtle", icon_name="trash")
        self.btn_clear_history.setVisible(False)
        self.btn_clear_history.clicked.connect(self._clear_history)
        btn_open = FluentButton("Open Downloads Folder", icon_name="external")
        btn_open.clicked.connect(self._open_download_dir)
        header_row.addWidget(self.btn_clear_history)
        header_row.addWidget(btn_open)
        layout.addLayout(header_row)

        self.history_container = QVBoxLayout()
        self.history_container.setSpacing(10)

        # Empty State Card
        self.history_empty_card = FluentCard()
        empty_lay = QVBoxLayout(self.history_empty_card)
        empty_lay.setContentsMargins(24, 36, 24, 36)
        empty_lay.setSpacing(8)
        empty_lay.setAlignment(Qt.AlignCenter)
        empty_icon = FluentIconLabel("history", size=28, muted=True)
        empty_title = QLabel("No downloads yet in this session")
        empty_title.setObjectName("SectionTitle")
        empty_title.setAlignment(Qt.AlignCenter)
        empty_sub = QLabel("Completed YouTube videos and Spotify tracks will appear here with quick actions.")
        empty_sub.setObjectName("MutedLabel")
        empty_sub.setAlignment(Qt.AlignCenter)
        empty_lay.addWidget(empty_icon, 0, Qt.AlignCenter)
        empty_lay.addWidget(empty_title)
        empty_lay.addWidget(empty_sub)

        self.history_container.addWidget(self.history_empty_card)
        self.history_container.addStretch(1)
        layout.addLayout(self.history_container, 1)
        return self._wrap_scroll(page)

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 28)
        layout.setSpacing(16)

        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(3)
        title = QLabel("Settings & Components")
        title.setObjectName("PageTitle")
        sub = QLabel("Personalize the Windows 11 appearance and inspect bundled media tools.")
        sub.setObjectName("MutedLabel")
        hdr_text.addWidget(title)
        hdr_text.addWidget(sub)
        layout.addLayout(hdr_text)

        # Personalization Card
        theme_card = FluentCard()
        theme_lay = QHBoxLayout(theme_card)
        theme_lay.setContentsMargins(18, 16, 18, 16)
        theme_lay.setSpacing(14)
        theme_lay.addWidget(FluentIconLabel("moon", size=20, accent=True))
        t_text = QVBoxLayout()
        t_text.setSpacing(2)
        t_h = QLabel("Dark Mode (Windows 11 Mica)")
        t_h.setObjectName("SectionTitle")
        t_s = QLabel("Switch between Windows 11 Dark and Light Fluent appearance.")
        t_s.setObjectName("MutedLabel")
        t_text.addWidget(t_h)
        t_text.addWidget(t_s)
        theme_lay.addLayout(t_text, 1)
        self.tog_dark = FluentToggle(checked=self.cfg.theme == "dark")
        self.tog_dark.toggled.connect(self._toggle_theme)
        theme_lay.addWidget(self.tog_dark)
        layout.addWidget(theme_card)

        # Installed Components Card
        comp_card = FluentCard()
        comp_lay = QVBoxLayout(comp_card)
        comp_lay.setContentsMargins(18, 16, 18, 16)
        comp_lay.setSpacing(12)

        c_hdr = QLabel("Installed Engine Components")
        c_hdr.setObjectName("SectionTitle")
        comp_lay.addWidget(c_hdr)
        comp_lay.addWidget(CardDivider())

        # FFmpeg Row
        ff_row = QHBoxLayout()
        ff_text = QVBoxLayout()
        ff_text.setSpacing(2)
        ff_title = QLabel("FFmpeg Media Processor")
        ff_title.setStyleSheet("font-weight: 600;")
        self.ff_path_lbl = QLabel("")
        self.ff_path_lbl.setObjectName("MutedLabel")
        ff_text.addWidget(ff_title)
        ff_text.addWidget(self.ff_path_lbl)
        self.ff_badge = QLabel("Checking")
        self.ff_badge.setObjectName("PillBadge")
        ff_row.addLayout(ff_text, 1)
        ff_row.addWidget(self.ff_badge)
        comp_lay.addLayout(ff_row)

        comp_lay.addWidget(CardDivider())

        # yt-dlp Row
        yt_row = QHBoxLayout()
        yt_text = QVBoxLayout()
        yt_text.setSpacing(2)
        yt_title = QLabel("yt-dlp Extractor Engine")
        yt_title.setStyleSheet("font-weight: 600;")
        self.yt_path_lbl = QLabel("")
        self.yt_path_lbl.setObjectName("MutedLabel")
        yt_text.addWidget(yt_title)
        yt_text.addWidget(self.yt_path_lbl)
        self.yt_badge = QLabel("Bundled")
        self.yt_badge.setObjectName("PillBadge")
        yt_row.addLayout(yt_text, 1)
        yt_row.addWidget(self.yt_badge)
        comp_lay.addLayout(yt_row)

        comp_lay.addWidget(CardDivider())

        # Config Path Row
        cfg_row = QHBoxLayout()
        cfg_text = QVBoxLayout()
        cfg_text.setSpacing(2)
        cfg_title = QLabel("Configuration File")
        cfg_title.setStyleSheet("font-weight: 600;")
        self.cfg_path_lbl = QLabel(str(AppConfig.config_path()))
        self.cfg_path_lbl.setObjectName("MutedLabel")
        cfg_text.addWidget(cfg_title)
        cfg_text.addWidget(self.cfg_path_lbl)
        cfg_row.addLayout(cfg_text, 1)
        comp_lay.addLayout(cfg_row)

        comp_lay.addWidget(CardDivider())

        btn_row = QHBoxLayout()
        btn_recheck = FluentButton("Re-check Components", icon_name="search")
        btn_recheck.clicked.connect(self._refresh_dep_status)
        btn_uninstall = FluentButton("Repair / Uninstall StreamVault...", variant="danger")
        btn_uninstall.clicked.connect(self._launch_setup_uninstall)
        btn_row.addWidget(btn_recheck)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_uninstall)
        comp_lay.addLayout(btn_row)
        layout.addWidget(comp_card)

        # About Card
        about_card = FluentCard(alt=True)
        about_lay = QHBoxLayout(about_card)
        about_lay.setContentsMargins(18, 14, 18, 14)
        about_lay.addWidget(FluentIconLabel("info", size=18, muted=True))
        about_lbl = QLabel(f"{APP_NAME} v{APP_VERSION} · Windows 11 Fluent Edition · Powered by PySide6, yt-dlp, and FFmpeg")
        about_lbl.setObjectName("MutedLabel")
        about_lay.addWidget(about_lbl, 1)
        layout.addWidget(about_card)

        layout.addStretch(1)
        return self._wrap_scroll(page)

    def _refresh_dep_status(self) -> None:
        ffmpeg = find_binary("ffmpeg")
        ytdlp = find_binary("yt-dlp")
        ff_ok = "Ready" if ffmpeg else "Missing"
        yt_ok = "CLI + Module" if ytdlp else "Bundled Module"
        self.dep_status_lbl.setText(f"FFmpeg: {ff_ok}\nyt-dlp: {yt_ok}")

        self.ff_path_lbl.setText(ffmpeg or "Not found (place ffmpeg.exe in bin/ or PATH)")
        self.ff_badge.setText("Ready" if ffmpeg else "Missing")
        self.yt_path_lbl.setText(ytdlp or "Using bundled Python yt-dlp module")
        self.yt_badge.setText("CLI Found" if ytdlp else "Python Module")
        self.cfg_path_lbl.setText(str(AppConfig.config_path()))

    def _sync_from_config(self) -> None:
        self._loading = True
        idx = self.mode_control.findData(self.cfg.mode)
        self.mode_control.setCurrentIndex(max(0, idx))
        self._populate_format_and_quality(animate=False)

        c_idx = self.codec_combo.findData(self.cfg.codec)
        self.codec_combo.setCurrentIndex(max(0, c_idx))
        self.comp_slider.setValue(self.cfg.compression_crf)
        self._update_compression_label(self.cfg.compression_crf)
        self.path_input.setText(self.cfg.download_dir)
        self.tog_thumb.setChecked(self.cfg.embed_thumbnail)
        self.tog_meta.setChecked(self.cfg.embed_metadata)
        self.tog_playlist.setChecked(self.cfg.allow_playlists)
        self.tog_subs.setChecked(self.cfg.download_subtitles)
        self._loading = False

    def _populate_format_and_quality(self, animate: bool = True) -> None:
        mode = self.mode_control.currentData()
        self.filetype_combo.blockSignals(True)
        self.quality_combo.blockSignals(True)
        self.filetype_combo.clear()
        self.quality_combo.clear()

        if mode == "audio":
            for fmt in ["mp3", "m4a", "flac", "opus", "wav"]:
                self.filetype_combo.addItem(fmt.upper(), fmt)
            idx = self.filetype_combo.findData(self.cfg.audio_format)
            self.filetype_combo.setCurrentIndex(max(0, idx))

            for q, label in [
                ("Best", "Best Available"),
                ("320", "320 kbps (High)"),
                ("256", "256 kbps"),
                ("192", "192 kbps (Standard)"),
                ("128", "128 kbps (Compact)"),
                ("96", "96 kbps (Smallest)"),
            ]:
                self.quality_combo.addItem(label, q)
            q_idx = self.quality_combo.findData(self.cfg.audio_quality)
            self.quality_combo.setCurrentIndex(max(0, q_idx))
            self.codec_combo.setEnabled(False)
            self.tog_subs.setEnabled(False)
            self.video_adv_section.setExpanded(False, animate=animate)
        else:
            for fmt in ["mp4", "mkv", "webm"]:
                self.filetype_combo.addItem(fmt.upper(), fmt)
            idx = self.filetype_combo.findData(self.cfg.video_format)
            self.filetype_combo.setCurrentIndex(max(0, idx))

            for q in ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]:
                label = "Best Available (4K/8K)" if q == "Best" else q
                self.quality_combo.addItem(label, q)
            q_idx = self.quality_combo.findData(self.cfg.video_quality)
            self.quality_combo.setCurrentIndex(max(0, q_idx))
            self.codec_combo.setEnabled(True)
            self.tog_subs.setEnabled(True)
            self.video_adv_section.setExpanded(True, animate=animate)

        self.filetype_combo.blockSignals(False)
        self.quality_combo.blockSignals(False)

    def _on_mode_changed(self) -> None:
        self._populate_format_and_quality(animate=True)
        self._save_ui_to_config()

    def _on_compression_changed(self, val: int) -> None:
        self._update_compression_label(val)
        self._save_ui_to_config()

    def _update_compression_label(self, crf: int) -> None:
        if crf <= 19:
            desc = "Low Compression"
        elif crf <= 24:
            desc = "Balanced"
        elif crf <= 28:
            desc = "High Compression"
        else:
            desc = "Maximum Compression"
        self.comp_value_lbl.setText(f"{desc} · CRF {crf}")

    def _save_ui_to_config(self) -> None:
        if getattr(self, "_loading", False):
            return
        mode = str(self.mode_control.currentData() or "video")
        self.cfg.mode = mode
        if mode == "audio":
            self.cfg.audio_format = self.filetype_combo.currentData() or "mp3"
            self.cfg.audio_quality = self.quality_combo.currentData() or "320"
        else:
            self.cfg.video_format = self.filetype_combo.currentData() or "mp4"
            self.cfg.video_quality = self.quality_combo.currentData() or "1080p"
        self.cfg.codec = self.codec_combo.currentData() or "auto"
        self.cfg.compression_crf = self.comp_slider.value()
        self.cfg.download_dir = self.path_input.text()
        self.cfg.embed_thumbnail = self.tog_thumb.isChecked()
        self.cfg.embed_metadata = self.tog_meta.isChecked()
        self.cfg.allow_playlists = self.tog_playlist.isChecked()
        self.cfg.download_subtitles = self.tog_subs.isChecked()
        self.cfg.save()

    def _on_url_changed(self, text: str) -> None:
        if not text.strip() and self.preview_section.isExpanded():
            self.preview_section.setExpanded(False)
        if is_spotify_url(text):
            idx = self.mode_control.findData("audio")
            if idx >= 0 and self.mode_control.currentIndex() != idx:
                self.mode_control.setCurrentIndex(idx)

    def _paste_url(self) -> None:
        clip = QApplication.clipboard().text().strip()
        if clip:
            self.url_input.setText(clip)
            self._fetch_info()

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose Download Folder", self.path_input.text())
        if folder:
            self.path_input.setText(folder)
            self._save_ui_to_config()

    def _open_download_dir(self) -> None:
        path = Path(self.cfg.download_dir)
        path.mkdir(parents=True, exist_ok=True)
        _open_local_path(path)

    def _toggle_theme(self, dark: bool) -> None:
        theme = "dark" if dark else "light"
        self.cfg.theme = theme
        self.cfg.save()
        self.apply_theme(theme)
        self.info_bar._refresh_style()

    def _fetch_info(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            return
        self.btn_fetch.setEnabled(False)
        self.btn_fetch.setText("Fetching...")
        self.inspect_spinner.start()

        self._inspect_thread = QThread(self)
        self._inspect_worker = InspectWorker(url)
        self._inspect_worker.moveToThread(self._inspect_thread)
        self._inspect_thread.started.connect(self._inspect_worker.run)
        self._inspect_worker.finished.connect(self._on_inspect_done)
        self._inspect_worker.failed.connect(self._on_inspect_failed)
        self._inspect_worker.finished.connect(self._inspect_thread.quit)
        self._inspect_worker.failed.connect(self._inspect_thread.quit)
        self._inspect_thread.start()

    def _on_inspect_done(self, preview: MediaPreview, thumb_bytes: bytes | None) -> None:
        self.btn_fetch.setEnabled(True)
        self.btn_fetch.setText("Fetch Info")
        self.inspect_spinner.stop()

        self.prev_title.setText(preview.title)
        self.prev_sub.setText(preview.subtitle)

        if preview.source == "spotify":
            self.source_badge.setText("SPOTIFY")
            self.source_badge.setStyleSheet(
                "background: #1DB954; color: #000000; font-weight: 700; "
                "font-size: 10px; border-radius: 5px; padding: 2px 8px;"
            )
        else:
            self.source_badge.setText("YOUTUBE")
            self.source_badge.setStyleSheet(
                "background: #FF0000; color: #FFFFFF; font-weight: 700; "
                "font-size: 10px; border-radius: 5px; padding: 2px 8px;"
            )

        meta_parts: list[str] = []
        if preview.is_playlist:
            meta_parts.append(f"{preview.item_count} items")
        dur = _format_duration(preview.duration_sec)
        if dur:
            meta_parts.append(dur)
        if meta_parts:
            self.prev_meta_badge.setText(" · ".join(meta_parts))
            self.prev_meta_badge.setVisible(True)
        else:
            self.prev_meta_badge.setVisible(False)

        if thumb_bytes:
            pix = QPixmap()
            pix.loadFromData(thumb_bytes)
            self.thumb_label.setPixmap(_rounded_pixmap(pix, 120, 68, 6.0))
        else:
            self.thumb_label.setPixmap(QPixmap())
            self.thumb_label.setText("Audio" if preview.source == "spotify" else "Video")

        self.preview_section.setExpanded(True)

    def _on_inspect_failed(self, err: str) -> None:
        self.btn_fetch.setEnabled(True)
        self.btn_fetch.setText("Fetch Info")
        self.inspect_spinner.stop()
        self.info_bar.showMessage(f"Could not fetch media info: {err}", severity="warning")
        self.log_box.appendPlainText(f"Info fetch error: {err}")

    def _start_download(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            self.info_bar.showMessage("Please enter a YouTube or Spotify URL first.", severity="warning")
            return
        self._save_ui_to_config()
        self._cancel_event.clear()
        self.info_bar.setExpanded(False)
        self.btn_download.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.dl_spinner.start()
        self.progress_bar.setValue(0)
        self.progress_bar.setIndeterminate(True)
        self.log_box.clear()
        self.status_lbl.setText("Starting download...")
        self.speed_eta_lbl.setText("")

        self._dl_thread = QThread(self)
        self._dl_worker = DownloadWorker(url, self.cfg, self._cancel_event)
        self._dl_worker.moveToThread(self._dl_thread)
        self._dl_thread.started.connect(self._dl_worker.run)
        self._dl_worker.progress.connect(self._on_dl_progress)
        self._dl_worker.log.connect(self.log_box.appendPlainText)
        self._dl_worker.finished.connect(self._on_dl_finished)
        self._dl_worker.cancelled.connect(self._on_dl_cancelled)
        self._dl_worker.failed.connect(self._on_dl_failed)
        for sig in (self._dl_worker.finished, self._dl_worker.cancelled, self._dl_worker.failed):
            sig.connect(self._dl_thread.quit)
        self._dl_thread.start()

    def _cancel_download(self) -> None:
        self._cancel_event.set()
        self.status_lbl.setText("Cancelling...")
        self.btn_cancel.setEnabled(False)

    def _on_dl_progress(self, pct: float, status: str, speed: str, eta: str) -> None:
        val = int(max(0, min(100, pct)))
        if val > 2:
            self.progress_bar.setIndeterminate(False)
        self.progress_bar.setValue(val)
        self.status_lbl.setText(status)
        parts = [p for p in (speed, f"ETA {eta}" if eta else "") if p]
        self.speed_eta_lbl.setText(" · ".join(parts))

    def _on_dl_finished(self, files: list[str]) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.dl_spinner.stop()
        self.progress_bar.setIndeterminate(False)
        self.progress_bar.setValue(100)
        self.speed_eta_lbl.setText("")
        self.status_lbl.setText(f"Completed · {len(files)} file(s) saved")
        self.info_bar.showMessage(
            f"Saved {len(files)} file(s) to {self.cfg.download_dir}",
            severity="success",
            action_text="Open Folder",
        )
        for f in files:
            self.log_box.appendPlainText(f"Saved: {f}")
            self._add_history_item(Path(f))

    def _on_dl_cancelled(self) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.dl_spinner.stop()
        self.progress_bar.setIndeterminate(False)
        self.speed_eta_lbl.setText("")
        self.status_lbl.setText("Download cancelled")
        self.info_bar.showMessage("Download was cancelled.", severity="info")

    def _on_dl_failed(self, err: str) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.dl_spinner.stop()
        self.progress_bar.setIndeterminate(False)
        self.speed_eta_lbl.setText("")
        self.status_lbl.setText("Download failed")
        self.info_bar.showMessage(f"Download failed: {err}", severity="error")
        self.log_box.appendPlainText(f"Error: {err}")
        if not self.log_section.isExpanded():
            self._toggle_log_drawer()

    def _add_history_item(self, filepath: Path) -> None:
        self.history_empty_card.setVisible(False)
        self.btn_clear_history.setVisible(True)

        card = FluentCard(alt=False, interactive=True)
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)

        ext = filepath.suffix.lstrip(".").upper() or "FILE"
        ext_badge = QLabel(ext)
        ext_badge.setObjectName("PillBadge")
        ext_badge.setFixedWidth(54)
        ext_badge.setAlignment(Qt.AlignCenter)
        row.addWidget(ext_badge)

        info = QVBoxLayout()
        info.setSpacing(2)
        name_lbl = QLabel(filepath.name)
        name_lbl.setObjectName("SectionTitle")
        size_str = _format_file_size(filepath)
        ts = datetime.now().strftime("%H:%M")
        meta = f"{filepath.parent}" + (f" · {size_str}" if size_str else "") + f" · {ts}"
        path_lbl = QLabel(meta)
        path_lbl.setObjectName("MutedLabel")
        info.addWidget(name_lbl)
        info.addWidget(path_lbl)
        row.addLayout(info, 1)

        btn_folder = FluentButton("Folder", icon_name="folder")
        btn_folder.clicked.connect(lambda: _open_local_path(filepath.parent) if filepath.parent.exists() else None)
        btn_open = FluentButton("Open File", icon_name="external")
        btn_open.clicked.connect(lambda: _open_local_path(filepath) if filepath.exists() else None)
        row.addWidget(btn_folder)
        row.addWidget(btn_open)

        self.history_container.insertWidget(0, card)
        self._history_cards.append(card)
        self._animate_card_entrance(card)

    def _animate_card_entrance(self, card: QWidget) -> None:
        effect = QGraphicsOpacityEffect(card)
        effect.setOpacity(0.0)
        card.setGraphicsEffect(effect)

        op = QPropertyAnimation(effect, b"opacity", self)
        op.setDuration(240)
        op.setStartValue(0.0)
        op.setEndValue(1.0)
        op.setEasingCurve(QEasingCurve.OutCubic)

        pos = QPropertyAnimation(card, b"pos", self)
        pos.setDuration(240)
        pos.setStartValue(QPoint(card.x(), card.y() + 12))
        pos.setEndValue(QPoint(card.x(), card.y()))
        pos.setEasingCurve(QEasingCurve.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(op)
        group.addAnimation(pos)
        group.finished.connect(lambda: (card.setGraphicsEffect(None), self._active_item_anims.remove(group) if group in self._active_item_anims else None))
        self._active_item_anims.append(group)
        group.start()

    def _clear_history(self) -> None:
        for card in self._history_cards:
            self.history_container.removeWidget(card)
            card.deleteLater()
        self._history_cards.clear()
        self.btn_clear_history.setVisible(False)
        self.history_empty_card.setVisible(True)

    def _launch_setup_uninstall(self) -> None:
        for exe_name in ("StreamVaultUninstall.exe", "StreamVaultSetup.exe"):
            for base in (get_app_dir(), get_default_install_dir()):
                exe_path = base / exe_name
                if exe_path.is_file():
                    subprocess.Popen([str(exe_path), "--uninstall"])
                    return
        for c in (
            get_app_dir() / "setup_app.py",
            get_app_dir().parent / "setup" / "setup_app.py",
            get_default_install_dir() / "setup_app.py",
        ):
            if c.is_file():
                subprocess.Popen([sys.executable, str(c), "--uninstall"])
                return


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    win = StreamVaultApp()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
