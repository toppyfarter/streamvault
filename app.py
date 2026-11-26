"""StreamVault — Windows 11 Spotify & YouTube Downloader."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import requests
from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSlider,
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
    FadeStackedWidget,
    FluentButton,
    FluentCard,
    FluentToggle,
    FluentWindow,
    NavRailButton,
)

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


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
        self.resize(1040, 740)

        self._inspect_thread: QThread | None = None
        self._dl_thread: QThread | None = None
        self._cancel_event = threading.Event()
        self._history: list[dict] = []

        self._build_ui()
        self._sync_from_config()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Left Windows 11 Navigation Rail
        nav_rail = QFrame()
        nav_rail.setObjectName("NavRail")
        nav_rail.setFixedWidth(215)
        nav_layout = QVBoxLayout(nav_rail)
        nav_layout.setContentsMargins(10, 18, 10, 16)
        nav_layout.setSpacing(6)

        brand_title = QLabel(APP_NAME)
        brand_title.setStyleSheet("font-size: 18px; font-weight: 700; padding: 4px 10px;")
        brand_sub = QLabel(f"v{APP_VERSION}")
        brand_sub.setObjectName("MutedLabel")
        brand_sub.setStyleSheet("padding: 0px 10px 12px 10px;")
        nav_layout.addWidget(brand_title)
        nav_layout.addWidget(brand_sub)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        self.btn_nav_download = NavRailButton("⬇", "Downloader")
        self.btn_nav_history = NavRailButton("🕒", "History")
        self.btn_nav_settings = NavRailButton("⚙", "Settings")

        for idx, btn in enumerate([self.btn_nav_download, self.btn_nav_history, self.btn_nav_settings]):
            self.nav_group.addButton(btn, idx)
            nav_layout.addWidget(btn)

        self.btn_nav_download.setChecked(True)
        nav_layout.addStretch(1)

        # Dependency status pill at bottom of nav
        self.dep_status_lbl = QLabel()
        self.dep_status_lbl.setWordWrap(True)
        self.dep_status_lbl.setObjectName("MutedLabel")
        self.dep_status_lbl.setStyleSheet("padding: 8px 10px;")
        nav_layout.addWidget(self.dep_status_lbl)

        root_layout.addWidget(nav_rail)

        # Stacked Pages
        self.pages = FadeStackedWidget()
        root_layout.addWidget(self.pages, 1)

        self.pages.addWidget(self._build_download_page())
        self.pages.addWidget(self._build_history_page())
        self.pages.addWidget(self._build_settings_page())

        self.nav_group.idClicked.connect(self.pages.setCurrentIndex)
        self._refresh_dep_status()

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _build_download_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("Download Media")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Paste any YouTube video/playlist or Spotify track/album/playlist URL.")
        subtitle.setObjectName("MutedLabel")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # 1. URL Input Card
        url_card = FluentCard()
        url_lay = QVBoxLayout(url_card)
        url_lay.setContentsMargins(16, 16, 16, 16)
        url_lay.setSpacing(10)

        url_row = QHBoxLayout()
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://www.youtube.com/watch?v=... or https://open.spotify.com/track/...")
        self.url_input.textChanged.connect(self._on_url_changed)
        self.btn_paste = FluentButton("Paste")
        self.btn_paste.clicked.connect(self._paste_url)
        self.btn_fetch = FluentButton("Fetch Info")
        self.btn_fetch.clicked.connect(self._fetch_info)
        url_row.addWidget(self.url_input, 1)
        url_row.addWidget(self.btn_paste)
        url_row.addWidget(self.btn_fetch)
        url_lay.addLayout(url_row)

        # Preview Row
        self.preview_frame = QFrame()
        self.preview_frame.setVisible(False)
        prev_lay = QHBoxLayout(self.preview_frame)
        prev_lay.setContentsMargins(4, 6, 4, 2)
        prev_lay.setSpacing(14)

        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(112, 64)
        self.thumb_label.setAlignment(Qt.AlignCenter)
        self.thumb_label.setStyleSheet("border-radius: 6px; background: #141414;")
        prev_lay.addWidget(self.thumb_label)

        prev_text = QVBoxLayout()
        prev_text.setSpacing(3)
        self.source_badge = QLabel("YOUTUBE")
        self.source_badge.setFixedWidth(84)
        self.source_badge.setAlignment(Qt.AlignCenter)
        self.prev_title = QLabel("Title")
        self.prev_title.setObjectName("SectionTitle")
        self.prev_title.setWordWrap(True)
        self.prev_sub = QLabel("Subtitle")
        self.prev_sub.setObjectName("MutedLabel")
        prev_text.addWidget(self.source_badge)
        prev_text.addWidget(self.prev_title)
        prev_text.addWidget(self.prev_sub)
        prev_lay.addLayout(prev_text, 1)
        url_lay.addWidget(self.preview_frame)

        layout.addWidget(url_card)

        # 2. Format & Quality Card
        fmt_card = FluentCard()
        fmt_lay = QGridLayout(fmt_card)
        fmt_lay.setContentsMargins(16, 16, 16, 16)
        fmt_lay.setHorizontalSpacing(18)
        fmt_lay.setVerticalSpacing(12)

        fmt_header = QLabel("Format & Quality")
        fmt_header.setObjectName("SectionTitle")
        fmt_lay.addWidget(fmt_header, 0, 0, 1, 3)

        # Mode
        fmt_lay.addWidget(QLabel("Download Mode"), 1, 0)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Video + Audio", "video")
        self.mode_combo.addItem("Audio Only", "audio")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        fmt_lay.addWidget(self.mode_combo, 2, 0)

        # File Type
        fmt_lay.addWidget(QLabel("File Type"), 1, 1)
        self.filetype_combo = QComboBox()
        self.filetype_combo.currentIndexChanged.connect(self._save_ui_to_config)
        fmt_lay.addWidget(self.filetype_combo, 2, 1)

        # Quality
        fmt_lay.addWidget(QLabel("Quality"), 1, 2)
        self.quality_combo = QComboBox()
        self.quality_combo.currentIndexChanged.connect(self._save_ui_to_config)
        fmt_lay.addWidget(self.quality_combo, 2, 2)

        layout.addWidget(fmt_card)

        # 3. Advanced Options Card (Codec, Compression, Path, Toggles)
        adv_card = FluentCard()
        adv_lay = QVBoxLayout(adv_card)
        adv_lay.setContentsMargins(16, 16, 16, 16)
        adv_lay.setSpacing(14)

        adv_header = QLabel("Advanced Options")
        adv_header.setObjectName("SectionTitle")
        adv_lay.addWidget(adv_header)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)

        # Codec
        grid.addWidget(QLabel("Video Codec"), 0, 0)
        self.codec_combo = QComboBox()
        self.codec_combo.addItem("Automatic (Fastest)", "auto")
        self.codec_combo.addItem("H.264 (AVC — Max Compatibility)", "h264")
        self.codec_combo.addItem("H.265 (HEVC — Smaller Size)", "h265")
        self.codec_combo.currentIndexChanged.connect(self._save_ui_to_config)
        grid.addWidget(self.codec_combo, 1, 0)

        # Compression Slider
        comp_label_row = QHBoxLayout()
        comp_label_row.addWidget(QLabel("File Compression (Size vs Quality)"))
        self.comp_value_lbl = QLabel("Balanced (CRF 23)")
        self.comp_value_lbl.setObjectName("MutedLabel")
        comp_label_row.addStretch(1)
        comp_label_row.addWidget(self.comp_value_lbl)
        grid.addLayout(comp_label_row, 0, 1)

        self.comp_slider = QSlider(Qt.Horizontal)
        self.comp_slider.setRange(16, 34)
        self.comp_slider.setValue(23)
        self.comp_slider.valueChanged.connect(self._on_compression_changed)
        grid.addWidget(self.comp_slider, 1, 1)

        adv_lay.addLayout(grid)

        # Download Path
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Save To:"))
        self.path_input = QLineEdit()
        self.path_input.setReadOnly(True)
        self.btn_browse = FluentButton("Browse...")
        self.btn_browse.clicked.connect(self._browse_folder)
        self.btn_open_dir = FluentButton("Open Folder")
        self.btn_open_dir.clicked.connect(self._open_download_dir)
        path_row.addWidget(self.path_input, 1)
        path_row.addWidget(self.btn_browse)
        path_row.addWidget(self.btn_open_dir)
        adv_lay.addLayout(path_row)

        # Toggles Row
        toggles_row = QHBoxLayout()
        toggles_row.setSpacing(20)
        self.tog_thumb = self._make_labeled_toggle("Embed Thumbnail", True, toggles_row)
        self.tog_meta = self._make_labeled_toggle("Embed Metadata", True, toggles_row)
        self.tog_playlist = self._make_labeled_toggle("Download Playlists", True, toggles_row)
        self.tog_subs = self._make_labeled_toggle("Subtitles (EN)", False, toggles_row)
        toggles_row.addStretch(1)
        adv_lay.addLayout(toggles_row)

        layout.addWidget(adv_card)

        # 4. Action & Progress Card
        prog_card = FluentCard()
        prog_lay = QVBoxLayout(prog_card)
        prog_lay.setContentsMargins(16, 16, 16, 16)
        prog_lay.setSpacing(10)

        btn_row = QHBoxLayout()
        self.status_lbl = QLabel("Ready to download")
        self.status_lbl.setObjectName("SectionTitle")
        self.speed_eta_lbl = QLabel("")
        self.speed_eta_lbl.setObjectName("MutedLabel")
        btn_row.addWidget(self.status_lbl, 1)
        btn_row.addWidget(self.speed_eta_lbl)

        self.btn_cancel = FluentButton("Cancel", variant="danger")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_download)
        self.btn_download = FluentButton("Download", variant="accent")
        self.btn_download.setMinimumWidth(140)
        self.btn_download.clicked.connect(self._start_download)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_download)
        prog_lay.addLayout(btn_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        prog_lay.addWidget(self.progress_bar)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(90)
        self.log_box.setPlaceholderText("Activity log will appear here...")
        prog_lay.addWidget(self.log_box)

        layout.addWidget(prog_card)
        layout.addStretch(1)
        return self._wrap_scroll(page)

    def _make_labeled_toggle(self, label: str, checked: bool, parent_layout: QHBoxLayout) -> FluentToggle:
        wrap = QHBoxLayout()
        wrap.setSpacing(8)
        tog = FluentToggle(checked=checked)
        tog.toggled.connect(self._save_ui_to_config)
        lbl = QLabel(label)
        wrap.addWidget(tog)
        wrap.addWidget(lbl)
        parent_layout.addLayout(wrap)
        return tog

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header_row = QHBoxLayout()
        title = QLabel("Download History")
        title.setObjectName("PageTitle")
        header_row.addWidget(title)
        header_row.addStretch(1)
        btn_open = FluentButton("Open Downloads Folder")
        btn_open.clicked.connect(self._open_download_dir)
        header_row.addWidget(btn_open)
        layout.addLayout(header_row)

        self.history_container = QVBoxLayout()
        self.history_container.setSpacing(10)
        self.history_empty_lbl = QLabel("No downloads yet in this session.")
        self.history_empty_lbl.setObjectName("MutedLabel")
        self.history_container.addWidget(self.history_empty_lbl)
        self.history_container.addStretch(1)
        layout.addLayout(self.history_container, 1)
        return self._wrap_scroll(page)

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("Settings & Components")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        # Appearance Card
        theme_card = FluentCard()
        theme_lay = QHBoxLayout(theme_card)
        theme_lay.setContentsMargins(16, 16, 16, 16)
        t_text = QVBoxLayout()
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
        comp_lay.setContentsMargins(16, 16, 16, 16)
        comp_lay.setSpacing(8)
        c_h = QLabel("Installed Engine Components")
        c_h.setObjectName("SectionTitle")
        comp_lay.addWidget(c_h)
        self.comp_details_lbl = QLabel()
        self.comp_details_lbl.setWordWrap(True)
        self.comp_details_lbl.setObjectName("MutedLabel")
        comp_lay.addWidget(self.comp_details_lbl)

        btn_row = QHBoxLayout()
        btn_recheck = FluentButton("Re-check Components")
        btn_recheck.clicked.connect(self._refresh_dep_status)
        btn_uninstall = FluentButton("Repair / Uninstall StreamVault...", variant="danger")
        btn_uninstall.clicked.connect(self._launch_setup_uninstall)
        btn_row.addWidget(btn_recheck)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_uninstall)
        comp_lay.addLayout(btn_row)
        layout.addWidget(comp_card)

        layout.addStretch(1)
        return self._wrap_scroll(page)

    def _refresh_dep_status(self) -> None:
        ffmpeg = find_binary("ffmpeg")
        ytdlp = find_binary("yt-dlp")
        ff_ok = "Found" if ffmpeg else "Missing"
        yt_ok = "Found" if ytdlp else "Python module"
        self.dep_status_lbl.setText(f"FFmpeg: {ff_ok}\nyt-dlp: {yt_ok}")
        self.comp_details_lbl.setText(
            f"FFmpeg: {ffmpeg or 'Not found (run Setup to install)'}\n"
            f"yt-dlp CLI: {ytdlp or 'Using bundled Python yt-dlp'}\n"
            f"Config Path: {AppConfig.config_path()}"
        )

    def _sync_from_config(self) -> None:
        self._loading = True
        idx = self.mode_combo.findData(self.cfg.mode)
        self.mode_combo.setCurrentIndex(max(0, idx))
        self._populate_format_and_quality()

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

    def _populate_format_and_quality(self) -> None:
        mode = self.mode_combo.currentData()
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

        self.filetype_combo.blockSignals(False)
        self.quality_combo.blockSignals(False)

    def _on_mode_changed(self) -> None:
        self._populate_format_and_quality()
        self._save_ui_to_config()

    def _on_compression_changed(self, val: int) -> None:
        self._update_compression_label(val)
        self._save_ui_to_config()

    def _update_compression_label(self, crf: int) -> None:
        if crf <= 19:
            desc = "Low Compression · Largest Size"
        elif crf <= 24:
            desc = "Balanced · Default"
        elif crf <= 28:
            desc = "High Compression · Smaller Size"
        else:
            desc = "Maximum Compression · Smallest"
        self.comp_value_lbl.setText(f"{desc} (CRF {crf})")

    def _save_ui_to_config(self) -> None:
        if getattr(self, "_loading", False):
            return
        mode = self.mode_combo.currentData()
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
        if is_spotify_url(text):
            idx = self.mode_combo.findData("audio")
            if idx >= 0 and self.mode_combo.currentIndex() != idx:
                self.mode_combo.setCurrentIndex(idx)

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
        os.startfile(str(path))

    def _toggle_theme(self, dark: bool) -> None:
        theme = "dark" if dark else "light"
        self.cfg.theme = theme
        self.cfg.save()
        self.apply_theme(theme)

    def _fetch_info(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            return
        self.btn_fetch.setEnabled(False)
        self.btn_fetch.setText("Fetching...")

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
        self.preview_frame.setVisible(True)
        self.prev_title.setText(preview.title)
        self.prev_sub.setText(preview.subtitle)

        if preview.source == "spotify":
            self.source_badge.setText("SPOTIFY")
            self.source_badge.setStyleSheet(
                "background: #1DB954; color: #000000; font-weight: 700; "
                "font-size: 10px; border-radius: 4px; padding: 2px 6px;"
            )
        else:
            self.source_badge.setText("YOUTUBE")
            self.source_badge.setStyleSheet(
                "background: #FF0000; color: #FFFFFF; font-weight: 700; "
                "font-size: 10px; border-radius: 4px; padding: 2px 6px;"
            )

        if thumb_bytes:
            pix = QPixmap()
            pix.loadFromData(thumb_bytes)
            self.thumb_label.setPixmap(pix.scaled(112, 64, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        else:
            self.thumb_label.setText("🎵" if preview.source == "spotify" else "🎬")

    def _on_inspect_failed(self, err: str) -> None:
        self.btn_fetch.setEnabled(True)
        self.btn_fetch.setText("Fetch Info")
        self.log_box.appendPlainText(f"Info fetch error: {err}")

    def _start_download(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            self.status_lbl.setText("Please enter a YouTube or Spotify URL first.")
            return
        self._save_ui_to_config()
        self._cancel_event.clear()
        self.btn_download.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.progress_bar.setValue(0)
        self.log_box.clear()
        self.status_lbl.setText("Starting download...")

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
        self.progress_bar.setValue(int(max(0, min(100, pct))))
        self.status_lbl.setText(status)
        parts = [p for p in (speed, f"ETA {eta}" if eta else "") if p]
        self.speed_eta_lbl.setText(" · ".join(parts))

    def _on_dl_finished(self, files: list[str]) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.progress_bar.setValue(100)
        self.speed_eta_lbl.setText("")
        self.status_lbl.setText(f"Done! Saved {len(files)} file(s).")
        for f in files:
            self.log_box.appendPlainText(f"Saved: {f}")
            self._add_history_item(Path(f))

    def _on_dl_cancelled(self) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.speed_eta_lbl.setText("")
        self.status_lbl.setText("Download cancelled.")

    def _on_dl_failed(self, err: str) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.speed_eta_lbl.setText("")
        self.status_lbl.setText("Download failed.")
        self.log_box.appendPlainText(f"Error: {err}")

    def _add_history_item(self, filepath: Path) -> None:
        self.history_empty_lbl.setVisible(False)
        card = FluentCard(alt=True)
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 10, 14, 10)
        info = QVBoxLayout()
        name_lbl = QLabel(filepath.name)
        name_lbl.setObjectName("SectionTitle")
        path_lbl = QLabel(str(filepath.parent))
        path_lbl.setObjectName("MutedLabel")
        info.addWidget(name_lbl)
        info.addWidget(path_lbl)
        row.addLayout(info, 1)

        btn_open = FluentButton("Open File")
        btn_open.clicked.connect(lambda: os.startfile(str(filepath)) if filepath.exists() else None)
        row.addWidget(btn_open)
        self.history_container.insertWidget(0, card)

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
