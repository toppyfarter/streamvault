from __future__ import annotations

import faulthandler
import html
import importlib.util
import os
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable

import requests


def _prepare_windows_qt_dll_paths() -> None:
    if os.name != "nt":
        return
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        candidates.extend([mp, mp / "PySide6", mp / "shiboken6"])
        plugins_dir = mp / "PySide6" / "plugins"
        if plugins_dir.is_dir() and not os.environ.get("QT_PLUGIN_PATH"):
            os.environ["QT_PLUGIN_PATH"] = str(plugins_dir)
    for pkg in ("PySide6", "shiboken6"):
        try:
            spec = importlib.util.find_spec(pkg)
            if spec and spec.submodule_search_locations:
                for loc in spec.submodule_search_locations:
                    candidates.append(Path(loc))
        except Exception:
            pass
    candidates.append(Path(sys.executable).resolve().parent)

    path_parts = os.environ.get("PATH", "").split(os.pathsep) if os.environ.get("PATH") else []
    add_dll = getattr(os, "add_dll_directory", None)
    for d in candidates:
        if d.is_dir():
            s = str(d)
            if add_dll is not None:
                try:
                    add_dll(s)
                except OSError:
                    pass
            if s not in path_parts:
                path_parts.insert(0, s)
    os.environ["PATH"] = os.pathsep.join(path_parts)


_prepare_windows_qt_dll_paths()

try:
    from PySide6.QtCore import (
        QEasingCurve,
        QObject,
        QParallelAnimationGroup,
        QPoint,
        QPropertyAnimation,
        Qt,
        QThread,
        QTimer,
        QUrl,
        Signal,
    )
except ImportError as _qt_exc:
    if os.name == "nt" and "DLL load failed" in str(_qt_exc):
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            f"PySide6 failed to load QtCore:\n{_qt_exc}\n\n"
            "Please install or repair the Microsoft Visual C++ 2015-2022 Redistributable (x64) "
            "or run setup_runtime.cmd / setup_local.cmd.",
            "StreamVault — Missing Runtime DLL",
            0x10,
        )
    raise
from PySide6.QtGui import QDesktopServices, QFont, QPainter, QPainterPath, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.ai_matcher import (
    AI_PROVIDERS,
    AIComparisonResult,
    compare_platforms_with_ai,
    fetch_youtube_candidates,
)
from core.config import (
    APP_NAME,
    APP_VERSION,
    AppConfig,
    find_binary,
    get_data_dir,
)
from core.downloader import (
    DownloadCancelled,
    MediaPreview,
    PlaylistEntry,
    download_media,
    inspect_url,
)
from core.geo_locale import detect_ip_language
from core.i18n import (
    LANGUAGES,
    SUPPORTED_LANGUAGE_CODES,
    get_language_display,
    resolve_language,
    tr,
)
from core.spotify_resolver import is_spotify_url
from core.updater import (
    ReleaseInfo,
    apply_update_and_restart,
    download_release_asset,
    fetch_latest_release,
    is_newer_version,
)
from ui.fluent import (
    PALETTES,
    CardDivider,
    CollapsibleSection,
    FluentButton,
    FluentCard,
    FluentCheckBox,
    FluentComboBox,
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
from ui.language_picker import LanguageSearchPicker

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


_ACTIVE_THREADS: set[QThread] = set()
_ACTIVE_WORKERS: dict[QThread, QObject] = {}
_CRASH_LOG_HANDLE = None


def _track_thread(thread: QThread, worker: QObject | None = None) -> QThread:
    _ACTIVE_THREADS.add(thread)
    if worker is not None:
        _ACTIVE_WORKERS[thread] = worker

    def _on_done() -> None:
        _ACTIVE_THREADS.discard(thread)
        w = _ACTIVE_WORKERS.pop(thread, None)
        if w is not None:
            w.deleteLater()
        thread.deleteLater()

    thread.finished.connect(_on_done)
    return thread


def _shutdown_active_threads(timeout_ms: int = 1200) -> None:
    for t in list(_ACTIVE_THREADS):
        try:
            if t.isRunning():
                t.quit()
        except RuntimeError:
            _ACTIVE_THREADS.discard(t)
            _ACTIVE_WORKERS.pop(t, None)
    for t in list(_ACTIVE_THREADS):
        try:
            if t.isRunning() and not t.wait(timeout_ms):
                t.terminate()
                t.wait(300)
        except RuntimeError:
            pass


def _show_crash_dialog(summary: str) -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, summary, f"{APP_NAME} — Error", 0x10)
        except Exception:
            pass


def _install_crash_handlers() -> None:
    global _CRASH_LOG_HANDLE
    try:
        crash_path = get_data_dir() / "crash.log"
        _CRASH_LOG_HANDLE = open(crash_path, "a", encoding="utf-8")
        faulthandler.enable(_CRASH_LOG_HANDLE, all_threads=True)
    except Exception:
        crash_path = None

    def _log_exc(prefix: str, exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            return
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"\n[{stamp}] {prefix}\n{tb_text}\n"
        try:
            if crash_path is not None:
                with open(crash_path, "a", encoding="utf-8") as f:
                    f.write(entry)
        except Exception:
            pass
        _show_crash_dialog(
            f"{exc_type.__name__}: {exc_value}\n\n"
            + (f"Details saved to:\n{crash_path}" if crash_path else tb_text[-600:])
        )

    sys.excepthook = lambda t, v, tb: _log_exc("UNHANDLED EXCEPTION", t, v, tb)
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda args: _log_exc(
            f"THREAD EXCEPTION ({args.thread.name if args.thread else 'unknown'})",
            args.exc_type,
            args.exc_value,
            args.exc_traceback,
        )


def _open_local_path(path: Path) -> None:
    if hasattr(os, "startfile"):
        os.startfile(str(path))
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _is_youtube_url(url: str) -> bool:
    low = (url or "").strip().lower()
    return any(
        host in low
        for host in (
            "youtube.com/",
            "youtu.be/",
            "music.youtube.com/",
            "m.youtube.com/",
        )
    )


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


class UpdateWorker(QObject):
    status = Signal(str, dict)
    progress = Signal(int, bool)  # (pct, indeterminate)
    up_to_date = Signal()
    ready_to_restart = Signal(str, str)  # (staging_path, asset_name)
    failed = Signal(str)

    def __init__(self, force_repair: bool = False) -> None:
        super().__init__()
        self.force_repair = force_repair
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            self.status.emit(
                "upd_repair_checking" if self.force_repair else "upd_checking", {}
            )
            self.progress.emit(0, True)

            release: ReleaseInfo | None = fetch_latest_release(timeout=8.0)
            if self._cancelled:
                return

            if not release:
                if self.force_repair:
                    self.failed.emit("__NO_RELEASE__")
                else:
                    self.up_to_date.emit()
                return

            if not self.force_repair and not is_newer_version(release.tag, APP_VERSION):
                self.status.emit("upd_uptodate", {})
                self.progress.emit(100, False)
                self.up_to_date.emit()
                return

            self.status.emit("upd_downloading", {"tag": release.tag})
            self.progress.emit(0, False)

            last_pct = [-1]
            last_status_ts = [0.0]

            def _on_prog(done: int, total: int) -> None:
                if self._cancelled:
                    raise InterruptedError("Cancelled")
                now = time.monotonic()
                if total > 0:
                    pct = int(min(100, done * 100 / total))
                    if pct != last_pct[0]:
                        last_pct[0] = pct
                        self.progress.emit(pct, False)
                    if now - last_status_ts[0] >= 0.25 or pct == 100:
                        last_status_ts[0] = now
                        done_mb = done / (1024 * 1024)
                        total_mb = total / (1024 * 1024)
                        self.status.emit(
                            "upd_downloading",
                            {"tag": f"{release.tag} ({done_mb:.1f} / {total_mb:.1f} MB · {pct}%)"},
                        )
                elif now - last_status_ts[0] >= 0.35:
                    last_status_ts[0] = now
                    done_mb = done / (1024 * 1024)
                    self.status.emit("upd_downloading", {"tag": f"{release.tag} ({done_mb:.1f} MB)"})

            staging = download_release_asset(
                release,
                on_progress=_on_prog,
                should_cancel=lambda: self._cancelled,
            )
            if self._cancelled:
                staging.unlink(missing_ok=True)
                return

            self.status.emit("upd_installing", {})
            self.progress.emit(100, False)
            self.ready_to_restart.emit(str(staging), release.asset_name)
        except InterruptedError:
            return
        except Exception as exc:
            if not self._cancelled:
                self.failed.emit(str(exc))


class UpdateWindow(FluentWindow):
    """Startup update checker and Repair downloader screen."""

    def __init__(
        self,
        cfg: AppConfig,
        force_repair: bool = False,
        on_continue: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.force_repair = force_repair
        self._on_continue = on_continue
        self._done = False
        self._thread: QThread | None = None

        lang = resolve_language(cfg.language, "en")
        title = tr(lang, "upd_repair_title") if force_repair else APP_NAME
        super().__init__(title, theme=cfg.theme)
        self.setFixedSize(460, 236)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowMaximizeButtonHint)

        self._build_ui()
        QTimer.singleShot(60, self._start_check)

    def _t(self, key: str, /, **kwargs: object) -> str:
        return tr(resolve_language(self.cfg.language, "en"), key, **kwargs)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        hdr.addWidget(FluentIconLabel("download", size=22, accent=True))
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        t_lbl = QLabel(self._t("upd_repair_title") if self.force_repair else APP_NAME)
        t_lbl.setObjectName("SectionTitle")
        t_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        v_lbl = QLabel(f"v{APP_VERSION}")
        v_lbl.setObjectName("MutedLabel")
        title_col.addWidget(t_lbl)
        title_col.addWidget(v_lbl)
        hdr.addLayout(title_col, 1)

        self.spinner = FluentSpinner(20)
        self.spinner.start()
        hdr.addWidget(self.spinner)
        root.addLayout(hdr)

        card = FluentCard()
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(16, 16, 16, 16)
        card_lay.setSpacing(12)

        self.status_lbl = QLabel(
            self._t("upd_repair_checking" if self.force_repair else "upd_checking")
        )
        self.status_lbl.setWordWrap(True)
        card_lay.addWidget(self.status_lbl)

        self.progress_bar = FluentProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setIndeterminate(True)
        card_lay.addWidget(self.progress_bar)
        root.addWidget(card)

        root.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_action = FluentButton(
            self._t("btn_cancel" if self.force_repair else "upd_skip"),
            variant="standard",
        )
        self.btn_action.clicked.connect(self._skip_or_close)
        btn_row.addWidget(self.btn_action)
        root.addLayout(btn_row)

    def _start_check(self) -> None:
        thread = QThread()
        worker = UpdateWorker(force_repair=self.force_repair)
        self._thread = _track_thread(thread, worker)
        self._worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.status.connect(self._on_status)
        worker.progress.connect(self._on_progress)
        worker.up_to_date.connect(self._on_up_to_date)
        worker.ready_to_restart.connect(self._on_ready_restart)
        worker.failed.connect(self._on_failed)
        for sig in (
            worker.up_to_date,
            worker.ready_to_restart,
            worker.failed,
        ):
            sig.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)
        thread.start()

    def _on_thread_finished(self) -> None:
        self._thread = None
        self._worker = None

    def _on_status(self, key: str, kwargs: dict) -> None:
        if not self._done:
            self.status_lbl.setText(self._t(key, **kwargs))

    def _on_progress(self, pct: int, indeterminate: bool) -> None:
        if not self._done:
            self.progress_bar.setIndeterminate(indeterminate)
            if not indeterminate:
                self.progress_bar.setValue(pct)

    def _on_up_to_date(self) -> None:
        if self._done:
            return
        self._done = True
        self.spinner.stop()
        self.progress_bar.setIndeterminate(False)
        self.progress_bar.setValue(100)
        QTimer.singleShot(260, self._continue_to_app)

    def _on_ready_restart(self, staging_path: str, asset_name: str) -> None:
        if self._done:
            return
        self._done = True
        self.spinner.stop()
        try:
            if self._thread is not None and self._thread.isRunning():
                self._thread.quit()
        except RuntimeError:
            self._thread = None
        apply_update_and_restart(Path(staging_path), asset_name)
        self.close()
        app = QApplication.instance()
        if app:
            app.quit()

    def _on_failed(self, err: str) -> None:
        if self._done:
            return
        self.spinner.stop()
        self.progress_bar.setIndeterminate(False)
        if self.force_repair:
            msg = self._t("upd_no_release") if err == "__NO_RELEASE__" else err
            self.status_lbl.setText(self._t("upd_failed", err=msg))
            self.btn_action.setText(self._t("btn_cancel"))
        else:
            self._done = True
            self._continue_to_app()

    def _cleanup_worker(self) -> None:
        worker = getattr(self, "_worker", None)
        if worker is not None:
            try:
                worker.cancel()
            except RuntimeError:
                pass
            self._worker = None
        thread = getattr(self, "_thread", None)
        if thread is not None:
            try:
                if thread.isRunning():
                    thread.quit()
            except RuntimeError:
                pass
            self._thread = None

    def _skip_or_close(self) -> None:
        self._cleanup_worker()
        if not self._done:
            self._done = True
            self._continue_to_app()
        else:
            self.close()

    def closeEvent(self, event) -> None:
        self._cleanup_worker()
        if not self._done and self._on_continue:
            self._done = True
            cb = self._on_continue
            self._on_continue = None
            QTimer.singleShot(0, cb)
        super().closeEvent(event)

    def _continue_to_app(self) -> None:
        if self._on_continue:
            cb = self._on_continue
            self._on_continue = None
            cb()
        self.close()


class InspectWorker(QObject):
    finished = Signal(str, object, object)  # (url, MediaPreview | None, thumbnail_bytes | None)
    failed = Signal(str, str)  # (url, error)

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
            self.finished.emit(self.url, preview, thumb_bytes)
        except Exception as exc:
            self.failed.emit(self.url, str(exc))


class GeoLocaleWorker(QObject):
    """Silently resolves the user's IP country into a StreamVault language code."""

    detected = Signal(str, str, str)  # (lang_code, country_code, country_name)

    def run(self) -> None:
        try:
            lang_code, cc, cname = detect_ip_language(SUPPORTED_LANGUAGE_CODES)
            self.detected.emit(lang_code, cc, cname)
        except Exception:
            self.detected.emit("en", "", "")


class CompareWorker(QObject):
    """Fetches YouTube candidates and compares source vs YouTube tracks via selected AI provider."""

    finished = Signal(int, object, object, object)  # (track_idx, source_track_dict, candidates, AIComparisonResult)
    failed = Signal(str)

    def __init__(
        self,
        track_idx: int,
        source_platform: str,
        source_track: dict,
        search_query: str,
        provider: str,
        api_key: str,
    ) -> None:
        super().__init__()
        self.track_idx = track_idx
        self.source_platform = source_platform
        self.source_track = source_track
        self.search_query = search_query
        self.provider = provider
        self.api_key = api_key

    def run(self) -> None:
        try:
            src = dict(self.source_track)
            candidates = fetch_youtube_candidates(self.search_query, limit=6)
            if not candidates:
                raise ValueError("No YouTube candidates found for comparison.")
            result = compare_platforms_with_ai(
                provider=self.provider,
                api_key=self.api_key,
                source_track=src,
                candidates=candidates,
                source_platform=self.source_platform,
            )
            self.finished.emit(self.track_idx, src, candidates, result)
        except Exception as exc:
            self.failed.emit(str(exc))


class DownloadWorker(QObject):
    progress = Signal(float, str, str, str)
    log = Signal(str, str, str)  # (level, stage, message)
    finished = Signal(list)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(
        self,
        url: str,
        cfg: AppConfig,
        cancel_event: threading.Event,
        selected_indices: list[int] | None = None,
        ai_api_key: str = "",
        prematched_urls: dict[int, str] | None = None,
    ) -> None:
        super().__init__()
        self.url = url
        self.cfg = cfg
        self.cancel_event = cancel_event
        self.selected_indices = selected_indices
        self.ai_api_key = ai_api_key
        self.prematched_urls = prematched_urls

    def run(self) -> None:
        try:
            files = download_media(
                self.url,
                self.cfg,
                on_progress=lambda p, s, sp, e: self.progress.emit(p, s, sp, e),
                on_log=lambda lvl, stg, msg: self.log.emit(lvl, stg, msg),
                cancel_event=self.cancel_event,
                selected_indices=self.selected_indices,
                ai_api_key=self.ai_api_key,
                prematched_urls=self.prematched_urls,
            )
            self.finished.emit([str(f) for f in files])
        except DownloadCancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class StreamVaultApp(FluentWindow):
    def __init__(self) -> None:
        self.cfg = AppConfig.load()
        self._detected_lang: str = "en"
        initial_lang = resolve_language(self.cfg.language, self._detected_lang)
        super().__init__(tr(initial_lang, "win_title", app=APP_NAME), theme=self.cfg.theme)
        self.setMinimumSize(960, 700)
        self.resize(1080, 790)

        self._inspect_thread: QThread | None = None
        self._dl_thread: QThread | None = None
        self._geo_thread: QThread | None = None
        self._cmp_thread: QThread | None = None
        self._cancel_event = threading.Event()
        self._history_entries: list[tuple[QWidget, FluentButton, FluentButton]] = []
        self._active_item_anims: list[QParallelAnimationGroup] = []
        self._status_state: tuple[str, dict] = ("status_ready", {})
        self._repair_win: UpdateWindow | None = None
        self._last_preview_url: str = ""
        self._last_preview: MediaPreview | None = None
        self._playlist_checks: list[tuple[int, FluentCheckBox]] = []
        self._prematched_urls: dict[int, str] = {}
        self._last_cmp_candidates: list[dict] = []
        self._last_cmp_track_idx: int = 1
        # Structured log records: (timestamp_str, level, stage, message)
        self._log_records: list[tuple[str, str, str, str]] = []

        # Auto-detect URL timer
        self._auto_inspect_timer = QTimer(self)
        self._auto_inspect_timer.setSingleShot(True)
        self._auto_inspect_timer.setInterval(550)
        self._auto_inspect_timer.timeout.connect(self._on_auto_inspect_timeout)

        self._build_ui()
        self._sync_from_config()
        self._retranslate_ui()
        self._start_geo_locale()
        self._append_log("INFO", "SYSTEM", f"{APP_NAME} v{APP_VERSION} initialized and ready.")

    def _active_lang(self) -> str:
        return resolve_language(self.cfg.language, self._detected_lang)

    def _t(self, key: str, /, **kwargs: object) -> str:
        return tr(self._active_lang(), key, **kwargs)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.nav_rail.snapIndicator()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Left NavigationView Rail
        self.nav_rail = NavRail(expanded_width=222, compact_width=60)
        nav_layout = QVBoxLayout(self.nav_rail)
        nav_layout.setContentsMargins(8, 12, 8, 14)
        nav_layout.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(4, 2, 4, 10)
        top_row.setSpacing(8)

        self.btn_nav_toggle = FluentButton("", variant="subtle", icon_name="menu")
        self.btn_nav_toggle.setFixedSize(36, 34)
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

        self.dep_card = FluentCard(alt=True)
        dep_lay = QVBoxLayout(self.dep_card)
        dep_lay.setContentsMargins(12, 10, 12, 10)
        dep_lay.setSpacing(2)
        self.dep_hdr = QLabel("Engine Status")
        self.dep_hdr.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.dep_status_lbl = QLabel()
        self.dep_status_lbl.setWordWrap(True)
        self.dep_status_lbl.setObjectName("MutedLabel")
        dep_lay.addWidget(self.dep_hdr)
        dep_lay.addWidget(self.dep_status_lbl)
        nav_layout.addWidget(self.dep_card)

        root_layout.addWidget(self.nav_rail)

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

        header_row = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(3)
        self.dl_title_lbl = QLabel()
        self.dl_title_lbl.setObjectName("PageTitle")
        self.dl_sub_lbl = QLabel()
        self.dl_sub_lbl.setObjectName("MutedLabel")
        header_text.addWidget(self.dl_title_lbl)
        header_text.addWidget(self.dl_sub_lbl)
        header_row.addLayout(header_text, 1)
        layout.addLayout(header_row)

        # 1. URL Input Card + Auto-Detected Preview & Playlist Selector
        url_card = FluentCard()
        url_lay = QVBoxLayout(url_card)
        url_lay.setContentsMargins(16, 16, 16, 16)
        url_lay.setSpacing(10)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        url_row.addWidget(FluentIconLabel("link", size=17, accent=True))
        self.url_input = QLineEdit()
        self.url_input.setClearButtonEnabled(True)
        self.url_input.textChanged.connect(self._on_url_changed)
        self.url_input.returnPressed.connect(self._fetch_info)

        self.btn_paste = FluentButton("", icon_name="paste")
        self.btn_paste.clicked.connect(self._paste_url)
        self.btn_fetch = FluentButton("", icon_name="search")
        self.btn_fetch.clicked.connect(self._fetch_info)
        self.inspect_spinner = FluentSpinner(18)
        self.inspect_spinner.setVisible(False)

        url_row.addWidget(self.url_input, 1)
        url_row.addWidget(self.inspect_spinner)
        url_row.addWidget(self.btn_paste)
        url_row.addWidget(self.btn_fetch)
        url_lay.addLayout(url_row)

        # Searching Style dropdown ("Simple", "Strict", "AI-assisted") — ignored for YouTube URLs
        self.search_style_row_widget = QWidget()
        style_row = QHBoxLayout(self.search_style_row_widget)
        style_row.setContentsMargins(0, 0, 0, 0)
        style_row.setSpacing(10)
        self.lbl_search_style = QLabel()
        self.lbl_search_style.setObjectName("MutedLabel")
        style_row.addWidget(self.lbl_search_style)
        self.dl_search_style_combo = FluentComboBox()
        self.dl_search_style_combo.setMinimumWidth(190)
        self.dl_search_style_combo.addItem("Simple", "simple")
        self.dl_search_style_combo.addItem("Strict", "strict")
        self.dl_search_style_combo.addItem("AI-assisted", "ai-assisted")
        self.dl_search_style_combo.currentIndexChanged.connect(self._on_dl_search_style_changed)
        style_row.addWidget(self.dl_search_style_combo)
        style_row.addStretch(1)
        url_lay.addWidget(self.search_style_row_widget)

        # Conditional AI-assisted bars (ONLY visible when "AI-assisted" is selected)
        self.ai_bars_widget = QWidget()
        self.ai_bars_widget.setVisible(False)
        ai_bars_lay = QVBoxLayout(self.ai_bars_widget)
        ai_bars_lay.setContentsMargins(0, 4, 0, 2)
        ai_bars_lay.setSpacing(8)
        ai_bars_lay.addWidget(CardDivider())

        ai_prov_row = QHBoxLayout()
        ai_prov_row.setSpacing(10)
        self.lbl_ai_provider = QLabel()
        self.lbl_ai_provider.setObjectName("MutedLabel")
        self.lbl_ai_provider.setMinimumWidth(90)
        ai_prov_row.addWidget(self.lbl_ai_provider)
        self.ai_provider_combo = FluentComboBox()
        self.ai_provider_combo.setMinimumWidth(220)
        for pid, plabel, _model in AI_PROVIDERS:
            self.ai_provider_combo.addItem(plabel, pid)
        self.ai_provider_combo.currentIndexChanged.connect(self._on_ai_provider_changed)
        ai_prov_row.addWidget(self.ai_provider_combo, 1)
        ai_bars_lay.addLayout(ai_prov_row)

        ai_key_row = QHBoxLayout()
        ai_key_row.setSpacing(8)
        self.lbl_ai_api_key = QLabel()
        self.lbl_ai_api_key.setObjectName("MutedLabel")
        self.lbl_ai_api_key.setMinimumWidth(90)
        ai_key_row.addWidget(self.lbl_ai_api_key)
        self.ai_key_input = QLineEdit()
        self.ai_key_input.setEchoMode(QLineEdit.Password)
        self.ai_key_input.setClearButtonEnabled(True)
        self.btn_toggle_key = FluentButton("", variant="subtle")
        self.btn_toggle_key.setFixedHeight(32)
        self.btn_toggle_key.clicked.connect(self._toggle_api_key_visibility)
        self.btn_compare_ai = FluentButton("", variant="accent", icon_name="search")
        self.btn_compare_ai.setFixedHeight(32)
        self.btn_compare_ai.clicked.connect(self._run_ai_comparison)
        self.compare_spinner = FluentSpinner(16)
        self.compare_spinner.setVisible(False)
        ai_key_row.addWidget(self.ai_key_input, 1)
        ai_key_row.addWidget(self.btn_toggle_key)
        ai_key_row.addWidget(self.compare_spinner)
        ai_key_row.addWidget(self.btn_compare_ai)
        ai_bars_lay.addLayout(ai_key_row)
        url_lay.addWidget(self.ai_bars_widget)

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

        self.prev_title = QLabel("")
        self.prev_title.setObjectName("SectionTitle")
        self.prev_title.setWordWrap(True)
        self.prev_sub = QLabel("")
        self.prev_sub.setObjectName("MutedLabel")

        prev_text.addLayout(badge_row)
        prev_text.addWidget(self.prev_title)
        prev_text.addWidget(self.prev_sub)
        prev_lay.addLayout(prev_text, 1)
        prev_outer.addLayout(prev_lay)

        # Interactive Playlist Item Checklist (auto-shown when playlist detected)
        self.playlist_panel = QWidget()
        self.playlist_panel.setVisible(False)
        pl_lay = QVBoxLayout(self.playlist_panel)
        pl_lay.setContentsMargins(0, 6, 0, 0)
        pl_lay.setSpacing(8)
        pl_lay.addWidget(CardDivider())

        pl_hdr_row = QHBoxLayout()
        pl_hdr_row.setSpacing(8)
        self.pl_header_lbl = QLabel()
        self.pl_header_lbl.setObjectName("SectionTitle")
        self.pl_count_badge = QLabel("")
        self.pl_count_badge.setObjectName("PillBadge")
        self.btn_pl_all = FluentButton("", variant="subtle")
        self.btn_pl_all.setMinimumHeight(28)
        self.btn_pl_all.clicked.connect(lambda: self._set_all_playlist_items(True))
        self.btn_pl_none = FluentButton("", variant="subtle")
        self.btn_pl_none.setMinimumHeight(28)
        self.btn_pl_none.clicked.connect(lambda: self._set_all_playlist_items(False))

        pl_hdr_row.addWidget(self.pl_header_lbl)
        pl_hdr_row.addWidget(self.pl_count_badge)
        pl_hdr_row.addStretch(1)
        pl_hdr_row.addWidget(self.btn_pl_all)
        pl_hdr_row.addWidget(self.btn_pl_none)
        pl_lay.addLayout(pl_hdr_row)

        self.pl_scroll = QScrollArea()
        self.pl_scroll.setWidgetResizable(True)
        self.pl_scroll.setFixedHeight(190)
        self.pl_list_host = QWidget()
        self.pl_list_layout = QVBoxLayout(self.pl_list_host)
        self.pl_list_layout.setContentsMargins(2, 2, 6, 2)
        self.pl_list_layout.setSpacing(4)
        self.pl_list_layout.addStretch(1)
        self.pl_scroll.setWidget(self.pl_list_host)
        pl_lay.addWidget(self.pl_scroll)

        prev_outer.addWidget(self.playlist_panel)

        # Cross-Platform AI Comparison Panel (before downloading)
        self.comparison_panel = QWidget()
        self.comparison_panel.setVisible(False)
        cmp_lay = QVBoxLayout(self.comparison_panel)
        cmp_lay.setContentsMargins(0, 6, 0, 0)
        cmp_lay.setSpacing(8)
        cmp_lay.addWidget(CardDivider())

        cmp_hdr = QHBoxLayout()
        cmp_hdr.setSpacing(8)
        self.cmp_header_lbl = QLabel()
        self.cmp_header_lbl.setObjectName("SectionTitle")
        self.cmp_verdict_badge = QLabel("")
        self.cmp_verdict_badge.setObjectName("PillBadge")
        cmp_hdr.addWidget(self.cmp_header_lbl)
        cmp_hdr.addStretch(1)
        cmp_hdr.addWidget(self.cmp_verdict_badge)
        cmp_lay.addLayout(cmp_hdr)

        cmp_grid = QGridLayout()
        cmp_grid.setHorizontalSpacing(12)
        cmp_grid.setVerticalSpacing(6)
        self.cmp_src_card = FluentCard(alt=True)
        src_c_lay = QVBoxLayout(self.cmp_src_card)
        src_c_lay.setContentsMargins(12, 10, 12, 10)
        src_c_lay.setSpacing(3)
        self.cmp_src_col_lbl = QLabel()
        self.cmp_src_col_lbl.setObjectName("MutedLabel")
        self.cmp_src_title_lbl = QLabel("-")
        self.cmp_src_title_lbl.setObjectName("SectionTitle")
        self.cmp_src_title_lbl.setWordWrap(True)
        self.cmp_src_meta_lbl = QLabel("")
        self.cmp_src_meta_lbl.setObjectName("MutedLabel")
        self.cmp_src_meta_lbl.setWordWrap(True)
        src_c_lay.addWidget(self.cmp_src_col_lbl)
        src_c_lay.addWidget(self.cmp_src_title_lbl)
        src_c_lay.addWidget(self.cmp_src_meta_lbl)

        self.cmp_yt_card = FluentCard(alt=True)
        yt_c_lay = QVBoxLayout(self.cmp_yt_card)
        yt_c_lay.setContentsMargins(12, 10, 12, 10)
        yt_c_lay.setSpacing(3)
        self.cmp_yt_col_lbl = QLabel()
        self.cmp_yt_col_lbl.setObjectName("MutedLabel")
        self.cmp_yt_title_lbl = QLabel("-")
        self.cmp_yt_title_lbl.setObjectName("SectionTitle")
        self.cmp_yt_title_lbl.setWordWrap(True)
        self.cmp_yt_meta_lbl = QLabel("")
        self.cmp_yt_meta_lbl.setObjectName("MutedLabel")
        self.cmp_yt_meta_lbl.setWordWrap(True)
        yt_c_lay.addWidget(self.cmp_yt_col_lbl)
        yt_c_lay.addWidget(self.cmp_yt_title_lbl)
        yt_c_lay.addWidget(self.cmp_yt_meta_lbl)

        cmp_grid.addWidget(self.cmp_src_card, 0, 0)
        cmp_grid.addWidget(self.cmp_yt_card, 0, 1)
        cmp_grid.setColumnStretch(0, 1)
        cmp_grid.setColumnStretch(1, 1)
        cmp_lay.addLayout(cmp_grid)

        self.cmp_summary_lbl = QLabel("")
        self.cmp_summary_lbl.setObjectName("MutedLabel")
        self.cmp_summary_lbl.setWordWrap(True)
        cmp_lay.addWidget(self.cmp_summary_lbl)

        self.cmp_cand_lbl = QLabel()
        self.cmp_cand_lbl.setObjectName("MutedLabel")
        cmp_lay.addWidget(self.cmp_cand_lbl)

        self.cmp_candidates_list = QListWidget()
        self.cmp_candidates_list.setFixedHeight(130)
        self.cmp_candidates_list.itemClicked.connect(self._on_cmp_candidate_clicked)
        cmp_lay.addWidget(self.cmp_candidates_list)
        self._refresh_comparison_style()
        prev_outer.addWidget(self.comparison_panel)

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
        self.fmt_header_lbl = QLabel()
        self.fmt_header_lbl.setObjectName("SectionTitle")
        fmt_hdr_row.addWidget(self.fmt_header_lbl)
        fmt_hdr_row.addStretch(1)
        fmt_lay.addLayout(fmt_hdr_row)

        fmt_grid = QGridLayout()
        fmt_grid.setHorizontalSpacing(18)
        fmt_grid.setVerticalSpacing(6)

        self.lbl_mode = QLabel()
        self.lbl_mode.setObjectName("MutedLabel")
        self.lbl_type = QLabel()
        self.lbl_type.setObjectName("MutedLabel")
        self.lbl_qual = QLabel()
        self.lbl_qual.setObjectName("MutedLabel")

        fmt_grid.addWidget(self.lbl_mode, 0, 0)
        fmt_grid.addWidget(self.lbl_type, 0, 1)
        fmt_grid.addWidget(self.lbl_qual, 0, 2)

        self.mode_control = FluentSegmentedControl()
        self.mode_control.addItem("Video + Audio", "video", icon_name="video")
        self.mode_control.addItem("Audio Only", "audio", icon_name="audio")
        self.mode_control.currentIndexChanged.connect(self._on_mode_changed)
        fmt_grid.addWidget(self.mode_control, 1, 0)

        self.filetype_combo = FluentComboBox()
        self.filetype_combo.currentIndexChanged.connect(self._save_ui_to_config)
        fmt_grid.addWidget(self.filetype_combo, 1, 1)

        self.quality_combo = FluentComboBox()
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

        self.adv_header_lbl = QLabel()
        self.adv_header_lbl.setObjectName("SectionTitle")
        adv_lay.addWidget(self.adv_header_lbl)

        self.video_adv_section = CollapsibleSection(expanded=True, duration_ms=220)
        vadv_lay = QVBoxLayout(self.video_adv_section.contentWidget())
        vadv_lay.setContentsMargins(0, 0, 0, 0)
        vadv_lay.setSpacing(12)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)

        self.lbl_codec = QLabel()
        self.lbl_codec.setObjectName("MutedLabel")
        grid.addWidget(self.lbl_codec, 0, 0)

        self.codec_combo = FluentComboBox()
        self.codec_combo.addItem("", "auto")
        self.codec_combo.addItem("", "h264")
        self.codec_combo.addItem("", "h265")
        self.codec_combo.currentIndexChanged.connect(self._save_ui_to_config)
        grid.addWidget(self.codec_combo, 1, 0)

        comp_label_row = QHBoxLayout()
        self.lbl_comp = QLabel()
        self.lbl_comp.setObjectName("MutedLabel")
        comp_label_row.addWidget(self.lbl_comp)
        self.comp_value_lbl = QLabel("")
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

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        path_row.addWidget(FluentIconLabel("folder", size=16, muted=True))
        self.path_lbl = QLabel()
        self.path_lbl.setObjectName("MutedLabel")
        path_row.addWidget(self.path_lbl)
        self.path_input = QLineEdit()
        self.path_input.setReadOnly(True)
        self.btn_browse = FluentButton("", icon_name="folder")
        self.btn_browse.clicked.connect(self._browse_folder)
        self.btn_open_dir = FluentButton("", icon_name="external")
        self.btn_open_dir.clicked.connect(self._open_download_dir)
        path_row.addWidget(self.path_input, 1)
        path_row.addWidget(self.btn_browse)
        path_row.addWidget(self.btn_open_dir)
        adv_lay.addLayout(path_row)

        adv_lay.addWidget(CardDivider())

        toggles_grid = QGridLayout()
        toggles_grid.setHorizontalSpacing(28)
        toggles_grid.setVerticalSpacing(10)
        self.tog_thumb, self.tog_thumb_lbl = self._make_grid_toggle(True, toggles_grid, 0, 0)
        self.tog_meta, self.tog_meta_lbl = self._make_grid_toggle(True, toggles_grid, 0, 1)
        toggles_grid.setColumnStretch(0, 1)
        toggles_grid.setColumnStretch(1, 1)
        adv_lay.addLayout(toggles_grid)

        layout.addWidget(adv_card)

        # 4. Action, Progress & Advanced Activity Log Card
        prog_card = FluentCard()
        prog_lay = QVBoxLayout(prog_card)
        prog_lay.setContentsMargins(16, 16, 16, 16)
        prog_lay.setSpacing(12)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.dl_spinner = FluentSpinner(18)
        self.dl_spinner.setVisible(False)
        btn_row.addWidget(self.dl_spinner)

        self.status_lbl = QLabel()
        self.status_lbl.setObjectName("SectionTitle")
        self.speed_eta_lbl = QLabel("")
        self.speed_eta_lbl.setObjectName("MutedLabel")
        btn_row.addWidget(self.status_lbl, 1)
        btn_row.addWidget(self.speed_eta_lbl)

        self.btn_cancel = FluentButton("", variant="danger", icon_name="close")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_download)
        self.btn_download = FluentButton("", variant="accent", icon_name="download")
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

        self.info_bar = FluentInfoBar()
        self.info_bar.actionClicked.connect(self._open_download_dir)
        prog_lay.addWidget(self.info_bar)

        # Advanced Activity Log Drawer
        log_hdr_row = QHBoxLayout()
        log_hdr_row.setSpacing(10)
        self.btn_toggle_log = FluentButton("", variant="subtle", icon_name="chevron_down")
        self.btn_toggle_log.clicked.connect(self._toggle_log_drawer)
        self.log_stats_badge = QLabel("")
        self.log_stats_badge.setObjectName("PillBadge")
        log_hdr_row.addWidget(self.btn_toggle_log)
        log_hdr_row.addWidget(self.log_stats_badge)
        log_hdr_row.addStretch(1)
        prog_lay.addLayout(log_hdr_row)

        self.log_section = CollapsibleSection(expanded=False, duration_ms=220)
        log_inner_lay = QVBoxLayout(self.log_section.contentWidget())
        log_inner_lay.setContentsMargins(0, 6, 0, 0)
        log_inner_lay.setSpacing(8)

        log_toolbar = QHBoxLayout()
        log_toolbar.setSpacing(8)

        self.log_filter_input = QLineEdit()
        self.log_filter_input.setClearButtonEnabled(True)
        self.log_filter_input.textChanged.connect(self._rerender_logs)
        log_toolbar.addWidget(self.log_filter_input, 1)

        self.log_level_combo = FluentComboBox()
        self.log_level_combo.setMinimumWidth(138)
        self.log_level_combo.addItem("", "all")
        self.log_level_combo.addItem("", "info")
        self.log_level_combo.addItem("", "warn")
        self.log_level_combo.currentIndexChanged.connect(self._rerender_logs)
        log_toolbar.addWidget(self.log_level_combo)

        self.tog_log_verbose_lbl = QLabel()
        self.tog_log_verbose_lbl.setObjectName("MutedLabel")
        self.tog_log_verbose = FluentToggle(checked=self.cfg.log_verbose)
        self.tog_log_verbose.toggled.connect(self._on_log_verbose_toggled)
        log_toolbar.addWidget(self.tog_log_verbose_lbl)
        log_toolbar.addWidget(self.tog_log_verbose)

        self.tog_log_autoscroll_lbl = QLabel()
        self.tog_log_autoscroll_lbl.setObjectName("MutedLabel")
        self.tog_log_autoscroll = FluentToggle(checked=True)
        log_toolbar.addWidget(self.tog_log_autoscroll_lbl)
        log_toolbar.addWidget(self.tog_log_autoscroll)

        self.btn_log_copy = FluentButton("", variant="standard")
        self.btn_log_copy.setMinimumHeight(30)
        self.btn_log_copy.clicked.connect(self._copy_logs)
        self.btn_log_export = FluentButton("", variant="standard")
        self.btn_log_export.setMinimumHeight(30)
        self.btn_log_export.clicked.connect(self._export_logs)
        self.btn_log_clear = FluentButton("", variant="subtle", icon_name="trash")
        self.btn_log_clear.setMinimumHeight(30)
        self.btn_log_clear.clicked.connect(self._clear_logs)

        log_toolbar.addWidget(self.btn_log_copy)
        log_toolbar.addWidget(self.btn_log_export)
        log_toolbar.addWidget(self.btn_log_clear)
        log_inner_lay.addLayout(log_toolbar)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(180)
        self.log_box.setMaximumHeight(240)
        mono_font = QFont("Cascadia Mono", 9)
        mono_font.setStyleHint(QFont.Monospace)
        self.log_box.setFont(mono_font)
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
        checked: bool,
        grid: QGridLayout,
        row: int,
        col: int,
    ) -> tuple[FluentToggle, QLabel]:
        wrap = QHBoxLayout()
        wrap.setContentsMargins(4, 2, 4, 2)
        wrap.setSpacing(10)
        lbl = QLabel("")
        tog = FluentToggle(checked=checked)
        tog.toggled.connect(self._save_ui_to_config)
        wrap.addWidget(lbl, 1)
        wrap.addWidget(tog)
        grid.addLayout(wrap, row, col)
        return tog, lbl

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 28)
        layout.setSpacing(16)

        header_row = QHBoxLayout()
        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(3)
        self.hist_title_lbl = QLabel()
        self.hist_title_lbl.setObjectName("PageTitle")
        self.hist_sub_lbl = QLabel()
        self.hist_sub_lbl.setObjectName("MutedLabel")
        hdr_text.addWidget(self.hist_title_lbl)
        hdr_text.addWidget(self.hist_sub_lbl)
        header_row.addLayout(hdr_text, 1)

        self.btn_clear_history = FluentButton("", variant="subtle", icon_name="trash")
        self.btn_clear_history.setVisible(False)
        self.btn_clear_history.clicked.connect(self._clear_history)
        self.btn_open_downloads = FluentButton("", icon_name="external")
        self.btn_open_downloads.clicked.connect(self._open_download_dir)
        header_row.addWidget(self.btn_clear_history)
        header_row.addWidget(self.btn_open_downloads)
        layout.addLayout(header_row)

        self.history_container = QVBoxLayout()
        self.history_container.setSpacing(10)

        self.history_empty_card = FluentCard()
        empty_lay = QVBoxLayout(self.history_empty_card)
        empty_lay.setContentsMargins(24, 36, 24, 36)
        empty_lay.setSpacing(8)
        empty_lay.setAlignment(Qt.AlignCenter)
        empty_icon = FluentIconLabel("history", size=28, muted=True)
        self.history_empty_title = QLabel()
        self.history_empty_title.setObjectName("SectionTitle")
        self.history_empty_title.setAlignment(Qt.AlignCenter)
        self.history_empty_sub = QLabel()
        self.history_empty_sub.setObjectName("MutedLabel")
        self.history_empty_sub.setAlignment(Qt.AlignCenter)
        empty_lay.addWidget(empty_icon, 0, Qt.AlignCenter)
        empty_lay.addWidget(self.history_empty_title)
        empty_lay.addWidget(self.history_empty_sub)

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
        self.set_title_lbl = QLabel()
        self.set_title_lbl.setObjectName("PageTitle")
        self.set_sub_lbl = QLabel()
        self.set_sub_lbl.setObjectName("MutedLabel")
        hdr_text.addWidget(self.set_title_lbl)
        hdr_text.addWidget(self.set_sub_lbl)
        layout.addLayout(hdr_text)

        pref_card = FluentCard()
        pref_lay = QVBoxLayout(pref_card)
        pref_lay.setContentsMargins(18, 16, 18, 16)
        pref_lay.setSpacing(14)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(14)
        theme_row.addWidget(FluentIconLabel("moon", size=20, accent=True))
        t_text = QVBoxLayout()
        t_text.setSpacing(2)
        self.set_dark_title = QLabel()
        self.set_dark_title.setObjectName("SectionTitle")
        self.set_dark_sub = QLabel()
        self.set_dark_sub.setObjectName("MutedLabel")
        t_text.addWidget(self.set_dark_title)
        t_text.addWidget(self.set_dark_sub)
        theme_row.addLayout(t_text, 1)
        self.tog_dark = FluentToggle(checked=self.cfg.theme == "dark")
        self.tog_dark.toggled.connect(self._toggle_theme)
        theme_row.addWidget(self.tog_dark)
        pref_lay.addLayout(theme_row)

        pref_lay.addWidget(CardDivider())

        lang_row = QHBoxLayout()
        lang_row.setSpacing(14)
        lang_row.addWidget(FluentIconLabel("globe", size=20, accent=True))
        l_text = QVBoxLayout()
        l_text.setSpacing(2)
        self.set_lang_title = QLabel()
        self.set_lang_title.setObjectName("SectionTitle")
        self.set_lang_sub = QLabel()
        self.set_lang_sub.setObjectName("MutedLabel")
        l_text.addWidget(self.set_lang_title)
        l_text.addWidget(self.set_lang_sub)
        lang_row.addLayout(l_text, 1)

        self.lang_picker = LanguageSearchPicker()
        self.lang_picker.setMinimumWidth(260)
        self.lang_picker.languageChanged.connect(self._on_language_changed)
        lang_row.addWidget(self.lang_picker)
        pref_lay.addLayout(lang_row)

        pref_lay.addWidget(CardDivider())

        strict_row = QHBoxLayout()
        strict_row.setSpacing(14)
        strict_row.addWidget(FluentIconLabel("audio", size=20, accent=True))
        s_text = QVBoxLayout()
        s_text.setSpacing(2)
        self.set_strict_title = QLabel()
        self.set_strict_title.setObjectName("SectionTitle")
        self.set_strict_sub = QLabel()
        self.set_strict_sub.setObjectName("MutedLabel")
        self.set_strict_sub.setWordWrap(True)
        s_text.addWidget(self.set_strict_title)
        s_text.addWidget(self.set_strict_sub)
        strict_row.addLayout(s_text, 1)
        self.set_search_style_combo = FluentComboBox()
        self.set_search_style_combo.setMinimumWidth(190)
        self.set_search_style_combo.addItem("Simple", "simple")
        self.set_search_style_combo.addItem("Strict", "strict")
        self.set_search_style_combo.addItem("AI-assisted", "ai-assisted")
        self.set_search_style_combo.currentIndexChanged.connect(self._on_set_search_style_changed)
        strict_row.addWidget(self.set_search_style_combo)
        pref_lay.addLayout(strict_row)

        layout.addWidget(pref_card)

        # Installed Components Card
        comp_card = FluentCard()
        comp_lay = QVBoxLayout(comp_card)
        comp_lay.setContentsMargins(18, 16, 18, 16)
        comp_lay.setSpacing(12)

        self.set_comp_header = QLabel()
        self.set_comp_header.setObjectName("SectionTitle")
        comp_lay.addWidget(self.set_comp_header)
        comp_lay.addWidget(CardDivider())

        ff_row = QHBoxLayout()
        ff_text = QVBoxLayout()
        ff_text.setSpacing(2)
        self.ff_title_lbl = QLabel()
        self.ff_title_lbl.setStyleSheet("font-weight: 600;")
        self.ff_path_lbl = QLabel("")
        self.ff_path_lbl.setObjectName("MutedLabel")
        ff_text.addWidget(self.ff_title_lbl)
        ff_text.addWidget(self.ff_path_lbl)
        self.ff_badge = QLabel()
        self.ff_badge.setObjectName("PillBadge")
        ff_row.addLayout(ff_text, 1)
        ff_row.addWidget(self.ff_badge)
        comp_lay.addLayout(ff_row)

        comp_lay.addWidget(CardDivider())

        yt_row = QHBoxLayout()
        yt_text = QVBoxLayout()
        yt_text.setSpacing(2)
        self.yt_title_lbl = QLabel()
        self.yt_title_lbl.setStyleSheet("font-weight: 600;")
        self.yt_path_lbl = QLabel("")
        self.yt_path_lbl.setObjectName("MutedLabel")
        yt_text.addWidget(self.yt_title_lbl)
        yt_text.addWidget(self.yt_path_lbl)
        self.yt_badge = QLabel()
        self.yt_badge.setObjectName("PillBadge")
        yt_row.addLayout(yt_text, 1)
        yt_row.addWidget(self.yt_badge)
        comp_lay.addLayout(yt_row)

        comp_lay.addWidget(CardDivider())

        cfg_row = QHBoxLayout()
        cfg_text = QVBoxLayout()
        cfg_text.setSpacing(2)
        self.cfg_title_lbl = QLabel()
        self.cfg_title_lbl.setStyleSheet("font-weight: 600;")
        self.cfg_path_lbl = QLabel(str(AppConfig.config_path()))
        self.cfg_path_lbl.setObjectName("MutedLabel")
        cfg_text.addWidget(self.cfg_title_lbl)
        cfg_text.addWidget(self.cfg_path_lbl)
        cfg_row.addLayout(cfg_text, 1)
        comp_lay.addLayout(cfg_row)

        comp_lay.addWidget(CardDivider())

        btn_row = QHBoxLayout()
        self.btn_repair = FluentButton("", variant="accent", icon_name="download")
        self.btn_repair.clicked.connect(self._repair_from_release)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_repair)
        comp_lay.addLayout(btn_row)
        layout.addWidget(comp_card)

        about_card = FluentCard(alt=True)
        about_lay = QHBoxLayout(about_card)
        about_lay.setContentsMargins(18, 14, 18, 14)
        about_lay.addWidget(FluentIconLabel("info", size=18, muted=True))
        self.about_lbl = QLabel()
        self.about_lbl.setObjectName("MutedLabel")
        about_lay.addWidget(self.about_lbl, 1)
        layout.addWidget(about_card)

        layout.addStretch(1)
        return self._wrap_scroll(page)

    def _retranslate_ui(self) -> None:
        self.setWindowTitle(self._t("win_title", app=APP_NAME))

        self.btn_nav_toggle.setToolTip(self._t("nav_toggle_tip"))
        self.btn_nav_download.setLabel(self._t("nav_download"))
        self.btn_nav_history.setLabel(self._t("nav_history"))
        self.btn_nav_settings.setLabel(self._t("nav_settings"))
        self.dep_hdr.setText(self._t("engine_status"))

        self.dl_title_lbl.setText(self._t("dl_title"))
        self.dl_sub_lbl.setText(self._t("dl_subtitle"))
        self.url_input.setPlaceholderText(self._t("url_placeholder"))
        self.btn_paste.setText(self._t("btn_paste"))
        self.btn_fetch.setText(
            self._t("btn_fetching" if not self.btn_fetch.isEnabled() else "btn_fetch")
        )

        self.pl_header_lbl.setText(self._t("pl_select_header"))
        self.btn_pl_all.setText(self._t("pl_select_all"))
        self.btn_pl_none.setText(self._t("pl_deselect_all"))
        self._update_playlist_count_badge()

        self.fmt_header_lbl.setText(self._t("fmt_header"))
        self.lbl_mode.setText(self._t("lbl_mode"))
        self.lbl_type.setText(self._t("lbl_filetype"))
        self.lbl_qual.setText(self._t("lbl_quality"))
        self.mode_control.setItemText(0, self._t("mode_video"))
        self.mode_control.setItemText(1, self._t("mode_audio"))

        self._loading = True
        self._populate_format_and_quality(animate=False)
        self.codec_combo.setItemText(0, self._t("codec_auto"))
        self.codec_combo.setItemText(1, self._t("codec_h264"))
        self.codec_combo.setItemText(2, self._t("codec_h265"))
        self._loading = False

        self.adv_header_lbl.setText(self._t("adv_header"))
        self.lbl_codec.setText(self._t("lbl_codec"))
        self.lbl_comp.setText(self._t("lbl_compression"))
        self._update_compression_label(self.comp_slider.value())

        self.path_lbl.setText(self._t("lbl_save_to"))
        self.btn_browse.setText(self._t("btn_browse"))
        self.btn_open_dir.setText(self._t("btn_open_folder"))

        self.tog_thumb_lbl.setText(self._t("tog_thumb"))
        self.tog_meta_lbl.setText(self._t("tog_meta"))

        self.btn_cancel.setText(self._t("btn_cancel"))
        self.btn_download.setText(self._t("btn_download"))
        self.btn_toggle_log.setText(self._t("btn_activity_log"))

        self.log_filter_input.setPlaceholderText(self._t("log_filter_placeholder"))
        self.log_level_combo.setItemText(0, self._t("log_level_all"))
        self.log_level_combo.setItemText(1, self._t("log_level_info"))
        self.log_level_combo.setItemText(2, self._t("log_level_warn"))
        self.tog_log_verbose_lbl.setText(self._t("log_verbose"))
        self.tog_log_autoscroll_lbl.setText(self._t("log_autoscroll"))
        self.btn_log_copy.setText(self._t("log_copy"))
        self.btn_log_export.setText(self._t("log_export"))
        self.btn_log_clear.setText(self._t("log_clear"))
        self.log_box.setPlaceholderText(self._t("log_placeholder"))
        self._update_log_stats_badge()

        key, kw = self._status_state
        if key:
            self.status_lbl.setText(self._t(key, **kw))

        self.hist_title_lbl.setText(self._t("hist_title"))
        self.hist_sub_lbl.setText(self._t("hist_subtitle"))
        self.btn_clear_history.setText(self._t("btn_clear"))
        self.btn_open_downloads.setText(self._t("btn_open_downloads"))
        self.history_empty_title.setText(self._t("hist_empty_title"))
        self.history_empty_sub.setText(self._t("hist_empty_sub"))
        for _, btn_folder, btn_open in self._history_entries:
            btn_folder.setText(self._t("btn_folder"))
            btn_open.setText(self._t("btn_open_file"))

        self.set_title_lbl.setText(self._t("set_title"))
        self.set_sub_lbl.setText(self._t("set_subtitle"))
        self.set_dark_title.setText(self._t("set_dark_title"))
        self.set_dark_sub.setText(self._t("set_dark_sub"))
        self.set_lang_title.setText(self._t("set_lang_title"))
        self.set_lang_sub.setText(self._t("set_lang_sub"))
        self.set_strict_title.setText(self._t("set_search_style_title"))
        self.set_strict_sub.setText(self._t("set_search_style_sub"))
        self.lbl_search_style.setText(self._t("lbl_search_style"))
        self.dl_search_style_combo.setItemText(0, self._t("style_simple"))
        self.dl_search_style_combo.setItemText(1, self._t("style_strict"))
        self.dl_search_style_combo.setItemText(2, self._t("style_ai"))
        self.set_search_style_combo.setItemText(0, self._t("style_simple"))
        self.set_search_style_combo.setItemText(1, self._t("style_strict"))
        self.set_search_style_combo.setItemText(2, self._t("style_ai"))
        self.lbl_ai_provider.setText(self._t("lbl_ai_provider"))
        self.lbl_ai_api_key.setText(self._t("lbl_ai_api_key"))
        prov_label = self.ai_provider_combo.currentText() or "AI"
        self.ai_key_input.setPlaceholderText(self._t("ai_key_placeholder", provider=prov_label))
        is_hidden = self.ai_key_input.echoMode() == QLineEdit.Password
        self.btn_toggle_key.setText(self._t("btn_show_key" if is_hidden else "btn_hide_key"))
        self.btn_compare_ai.setText(
            self._t("btn_comparing_ai" if not self.btn_compare_ai.isEnabled() else "btn_compare_ai")
        )
        self.cmp_header_lbl.setText(self._t("cmp_header"))
        self.cmp_src_col_lbl.setText(self._t("cmp_spotify_col"))
        self.cmp_yt_col_lbl.setText(self._t("cmp_youtube_col"))
        self.cmp_cand_lbl.setText(self._t("cmp_select_candidate"))
        self.lang_picker.setLanguageState(self.cfg.language, self._detected_lang, self._active_lang())
        self.set_comp_header.setText(self._t("set_comp_header"))
        self.ff_title_lbl.setText(self._t("set_ff_title"))
        self.yt_title_lbl.setText(self._t("set_yt_title"))
        self.cfg_title_lbl.setText(self._t("set_cfg_title"))
        self.btn_repair.setText(self._t("btn_repair"))
        self.about_lbl.setText(self._t("about_text", app=APP_NAME, ver=APP_VERSION))
        self._refresh_dep_status()

    def _refresh_dep_status(self) -> None:
        ffmpeg = find_binary("ffmpeg")
        ytdlp = find_binary("yt-dlp")
        ff_ok = self._t("badge_ready") if ffmpeg else self._t("badge_missing")
        yt_ok = self._t("dep_cli_mod") if ytdlp else self._t("dep_bundled")
        self.dep_status_lbl.setText(f"FFmpeg: {ff_ok}\nyt-dlp: {yt_ok}")
        self.ff_path_lbl.setText(ffmpeg or self._t("set_ff_missing"))
        self.ff_badge.setText(ff_ok)
        self.yt_path_lbl.setText(ytdlp or self._t("set_yt_bundled"))
        self.yt_badge.setText(self._t("badge_cli") if ytdlp else self._t("badge_pymod"))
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
        self.tog_log_verbose.setChecked(self.cfg.log_verbose)

        style = self.cfg.search_style if self.cfg.search_style in ("simple", "strict", "ai-assisted") else "strict"
        s_idx = self.dl_search_style_combo.findData(style)
        self.dl_search_style_combo.setCurrentIndex(max(0, s_idx))
        self.set_search_style_combo.setCurrentIndex(max(0, s_idx))

        p_idx = self.ai_provider_combo.findData(self.cfg.ai_provider)
        self.ai_provider_combo.setCurrentIndex(max(0, p_idx))

        self.lang_picker.setLanguageState(self.cfg.language, self._detected_lang, self._active_lang())
        self.lang_picker.refreshTheme()
        self._loading = False
        self._sync_search_style_visibility()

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
                ("Best", self._t("q_best_audio")),
                ("320", self._t("q_320")),
                ("256", "256 kbps"),
                ("192", self._t("q_192")),
                ("128", self._t("q_128")),
                ("96", self._t("q_96")),
            ]:
                self.quality_combo.addItem(label, q)
            q_idx = self.quality_combo.findData(self.cfg.audio_quality)
            self.quality_combo.setCurrentIndex(max(0, q_idx))
            self.codec_combo.setEnabled(False)
            self.video_adv_section.setExpanded(False, animate=animate)
        else:
            for fmt in ["mp4", "mkv", "webm"]:
                self.filetype_combo.addItem(fmt.upper(), fmt)
            idx = self.filetype_combo.findData(self.cfg.video_format)
            self.filetype_combo.setCurrentIndex(max(0, idx))
            for q in ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]:
                label = self._t("q_best_video") if q == "Best" else q
                self.quality_combo.addItem(label, q)
            q_idx = self.quality_combo.findData(self.cfg.video_quality)
            self.quality_combo.setCurrentIndex(max(0, q_idx))
            self.codec_combo.setEnabled(True)
            self.video_adv_section.setExpanded(True, animate=animate)

        self.filetype_combo.blockSignals(False)
        self.quality_combo.blockSignals(False)
        if animate:
            self.filetype_combo.pulseTransition()
            self.quality_combo.pulseTransition()

    def _on_mode_changed(self) -> None:
        self._populate_format_and_quality(animate=True)
        self._save_ui_to_config()

    def _start_geo_locale(self) -> None:
        thread = QThread()
        worker = GeoLocaleWorker()
        self._geo_thread = _track_thread(thread, worker)
        self._geo_worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.detected.connect(self._on_geo_detected)
        worker.detected.connect(thread.quit)
        thread.start()

    def _on_geo_detected(self, lang_code: str, _country_code: str, _country_name: str) -> None:
        if lang_code in SUPPORTED_LANGUAGE_CODES:
            self._detected_lang = lang_code
        else:
            self._detected_lang = "en"
        self.lang_picker.setLanguageState(self.cfg.language, self._detected_lang, self._active_lang())
        if self.cfg.language == "default":
            self._retranslate_ui()

    def _on_language_changed(self, code: str) -> None:
        if getattr(self, "_loading", False):
            return
        self.cfg.language = code or "default"
        self.cfg.save()
        self._retranslate_ui()

    def _on_dl_search_style_changed(self) -> None:
        if getattr(self, "_loading", False):
            return
        style = str(self.dl_search_style_combo.currentData() or "strict")
        self.set_search_style_combo.blockSignals(True)
        s_idx = self.set_search_style_combo.findData(style)
        self.set_search_style_combo.setCurrentIndex(max(0, s_idx))
        self.set_search_style_combo.blockSignals(False)
        self._apply_search_style(style)

    def _on_set_search_style_changed(self) -> None:
        if getattr(self, "_loading", False):
            return
        style = str(self.set_search_style_combo.currentData() or "strict")
        self.dl_search_style_combo.blockSignals(True)
        d_idx = self.dl_search_style_combo.findData(style)
        self.dl_search_style_combo.setCurrentIndex(max(0, d_idx))
        self.dl_search_style_combo.blockSignals(False)
        self._apply_search_style(style)

    def _sync_search_style_visibility(self) -> None:
        clean = self.url_input.text().strip() if hasattr(self, "url_input") else ""
        is_yt = (self._last_preview is not None and self._last_preview.source == "youtube") or (
            bool(clean) and not is_spotify_url(clean) and _is_youtube_url(clean)
        )
        self.search_style_row_widget.setVisible(not is_yt)
        style = str(self.dl_search_style_combo.currentData() or "strict")
        self.ai_bars_widget.setVisible((not is_yt) and (style == "ai-assisted"))
        if is_yt or style != "ai-assisted":
            self.comparison_panel.setVisible(False)

    def _apply_search_style(self, style: str) -> None:
        self._sync_search_style_visibility()
        self._save_ui_to_config()

    def _on_ai_provider_changed(self) -> None:
        if getattr(self, "_loading", False):
            return
        prov_label = self.ai_provider_combo.currentText() or "AI"
        self.ai_key_input.setPlaceholderText(self._t("ai_key_placeholder", provider=prov_label))
        self._save_ui_to_config()

    def _toggle_api_key_visibility(self) -> None:
        if self.ai_key_input.echoMode() == QLineEdit.Password:
            self.ai_key_input.setEchoMode(QLineEdit.Normal)
            self.btn_toggle_key.setText(self._t("btn_hide_key"))
        else:
            self.ai_key_input.setEchoMode(QLineEdit.Password)
            self.btn_toggle_key.setText(self._t("btn_show_key"))

    def _on_compression_changed(self, val: int) -> None:
        self._update_compression_label(val)
        self._save_ui_to_config()

    def _update_compression_label(self, crf: int) -> None:
        if crf <= 19:
            desc = self._t("comp_low")
        elif crf <= 24:
            desc = self._t("comp_balanced")
        elif crf <= 28:
            desc = self._t("comp_high")
        else:
            desc = self._t("comp_max")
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
        self.cfg.search_style = str(self.dl_search_style_combo.currentData() or "strict")
        self.cfg.ai_provider = str(self.ai_provider_combo.currentData() or "gemini")
        self.cfg.log_verbose = self.tog_log_verbose.isChecked()
        self.cfg.save()

    def _on_url_changed(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            self._auto_inspect_timer.stop()
            self._last_preview = None
            self._last_preview_url = ""
            self._prematched_urls.clear()
            self.comparison_panel.setVisible(False)
            self._sync_search_style_visibility()
            self._clear_playlist_panel()
            if self.preview_section.isExpanded():
                self.preview_section.setExpanded(False)
            return
        if clean != self._last_preview_url:
            self._last_preview = None
            self._prematched_urls.clear()
            self.comparison_panel.setVisible(False)
            self._clear_playlist_panel()

        self._sync_search_style_visibility()

        if is_spotify_url(clean):
            idx = self.mode_control.findData("audio")
            if idx >= 0 and self.mode_control.currentIndex() != idx:
                self.mode_control.setCurrentIndex(idx)

        if clean.startswith(("http://", "https://")) and clean != self._last_preview_url:
            self._auto_inspect_timer.start()

    def _on_auto_inspect_timeout(self) -> None:
        url = self.url_input.text().strip()
        if url and url != self._last_preview_url and self.btn_fetch.isEnabled():
            self._fetch_info()

    def _paste_url(self) -> None:
        clip = QApplication.clipboard().text().strip()
        if clip:
            self._auto_inspect_timer.stop()
            self.url_input.setText(clip)
            self._fetch_info()

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, self._t("dlg_choose_folder"), self.path_input.text()
        )
        if folder:
            self.path_input.setText(folder)
            self._save_ui_to_config()

    def _open_download_dir(self) -> None:
        path = Path(self.cfg.download_dir)
        path.mkdir(parents=True, exist_ok=True)
        _open_local_path(path)

    def _refresh_comparison_style(self) -> None:
        p = PALETTES.get(self.theme_mode, PALETTES["dark"])
        self.cmp_candidates_list.setStyleSheet(
            f"""
            QListWidget {{
                background-color: {p['input_bg']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                padding: 4px;
                outline: 0;
            }}
            QListWidget::item {{
                padding: 6px 10px;
                border-radius: 5px;
            }}
            QListWidget::item:hover {{
                background-color: {p['nav_hover']};
            }}
            QListWidget::item:selected {{
                background-color: {p['accent_subtle']};
                color: {p['accent']};
                font-weight: 600;
            }}
            """
        )

    def _toggle_theme(self, dark: bool) -> None:
        theme = "dark" if dark else "light"
        self.cfg.theme = theme
        self.cfg.save()
        self.apply_theme(theme)
        self.lang_picker.refreshTheme()
        self._refresh_comparison_style()
        self.info_bar._refresh_style()
        self._rerender_logs()

    def _set_status(self, key: str, **kwargs: object) -> None:
        self._status_state = (key, dict(kwargs))
        self.status_lbl.setText(self._t(key, **kwargs))

    def _clear_playlist_panel(self) -> None:
        for _, cb in self._playlist_checks:
            row_w = cb.parentWidget()
            if row_w:
                self.pl_list_layout.removeWidget(row_w)
                row_w.deleteLater()
        self._playlist_checks.clear()
        self.playlist_panel.setVisible(False)
        self._update_playlist_count_badge()

    def _populate_playlist_panel(self, entries: list[PlaylistEntry]) -> None:
        self._clear_playlist_panel()
        if not entries:
            return

        for entry in entries:
            row_w = QWidget()
            row_lay = QHBoxLayout(row_w)
            row_lay.setContentsMargins(4, 2, 4, 2)
            row_lay.setSpacing(10)

            label = f"#{entry.index}  {entry.title}"
            if entry.subtitle:
                label += f" — {entry.subtitle}"
            cb = FluentCheckBox(label, checked=True, parent=row_w)
            cb.toggled.connect(lambda _checked: self._update_playlist_count_badge())
            row_lay.addWidget(cb, 1)

            dur_str = _format_duration(entry.duration_sec)
            if dur_str:
                dur_lbl = QLabel(dur_str)
                dur_lbl.setObjectName("MutedLabel")
                row_lay.addWidget(dur_lbl)

            self.pl_list_layout.insertWidget(self.pl_list_layout.count() - 1, row_w)
            self._playlist_checks.append((entry.index, cb))

        self.playlist_panel.setVisible(True)
        self._update_playlist_count_badge()

    def _set_all_playlist_items(self, checked: bool) -> None:
        for _, cb in self._playlist_checks:
            cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(False)
        self._update_playlist_count_badge()

    def _update_playlist_count_badge(self) -> None:
        total = len(self._playlist_checks)
        if total == 0:
            self.pl_count_badge.setText("")
            return
        sel = sum(1 for _, cb in self._playlist_checks if cb.isChecked())
        self.pl_count_badge.setText(self._t("pl_selected_count", sel=sel, total=total))

    def _fetch_info(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            return
        self._auto_inspect_timer.stop()
        self.btn_fetch.setEnabled(False)
        self.btn_fetch.setText(self._t("btn_fetching"))
        self.inspect_spinner.start()
        self._append_log("INFO", "NETWORK", f"Inspecting URL: {url}")

        thread = QThread()
        worker = InspectWorker(url)
        self._inspect_thread = _track_thread(thread, worker)
        self._inspect_worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_inspect_done)
        worker.failed.connect(self._on_inspect_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.start()

    def _on_inspect_done(self, url: str, preview: MediaPreview, thumb_bytes: bytes | None) -> None:
        self.btn_fetch.setEnabled(True)
        self.btn_fetch.setText(self._t("btn_fetch"))
        self.inspect_spinner.stop()

        if url != self.url_input.text().strip():
            return

        self._last_preview_url = url
        self._last_preview = preview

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
            meta_parts.append(self._t("items_count", n=preview.item_count))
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

        if preview.is_playlist and preview.entries:
            self._populate_playlist_panel(preview.entries)
            self._append_log(
                "SUCCESS",
                "NETWORK",
                f"Detected {preview.source} playlist '{preview.title}' ({len(preview.entries)} items).",
            )
        else:
            self._clear_playlist_panel()
            self._append_log("SUCCESS", "NETWORK", f"Detected {preview.source} media: {preview.title}")

        self.preview_section.setExpanded(True)
        self._sync_search_style_visibility()
        if preview.source == "spotify" and str(self.dl_search_style_combo.currentData() or "strict") == "ai-assisted":
            if self.ai_key_input.text().strip():
                self._run_ai_comparison()
            else:
                self.comparison_panel.setVisible(True)
                self.cmp_verdict_badge.setText("AI-assisted")
                self.cmp_summary_lbl.setText(self._t("cmp_need_key"))

    def _run_ai_comparison(self) -> None:
        if self._last_preview is None:
            url = self.url_input.text().strip()
            if not url:
                self.info_bar.showMessage(self._t("msg_enter_url"), severity="warning")
                return
            self._fetch_info()
            return

        preview = self._last_preview
        if preview.source != "spotify" or not preview.spotify_tracks:
            self.comparison_panel.setVisible(False)
            self.info_bar.showMessage(self._t("cmp_spotify_only"), severity="info")
            return

        api_key = self.ai_key_input.text().strip()
        if not api_key:
            self.info_bar.showMessage(self._t("cmp_need_key"), severity="warning")
            return

        provider = str(self.ai_provider_combo.currentData() or "gemini")
        target_idx = 1
        for idx, cb in self._playlist_checks:
            if cb.isChecked():
                target_idx = idx
                break
        track_idx = target_idx
        sp_track = preview.spotify_tracks[min(target_idx - 1, len(preview.spotify_tracks) - 1)]
        source_platform = "Spotify"
        source_track = {
            "title": sp_track.title,
            "artist": sp_track.artist,
            "album": sp_track.album,
            "duration_sec": int(sp_track.duration_ms / 1000) if sp_track.duration_ms else 0,
        }
        search_query = sp_track.search_query

        self.btn_compare_ai.setEnabled(False)
        self.btn_compare_ai.setText(self._t("btn_comparing_ai"))
        self.compare_spinner.start()
        self._append_log("INFO", "AI-MATCH", self._t("cmp_comparing_msg", track=source_track["title"], provider=provider))

        thread = QThread()
        worker = CompareWorker(
            track_idx=track_idx,
            source_platform=source_platform,
            source_track=source_track,
            search_query=search_query,
            provider=provider,
            api_key=api_key,
        )
        self._cmp_thread = _track_thread(thread, worker)
        self._cmp_worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_cmp_finished)
        worker.failed.connect(self._on_cmp_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.start()

    def _on_cmp_finished(
        self,
        track_idx: int,
        src: dict,
        candidates: list[dict],
        result: AIComparisonResult,
    ) -> None:
        self.btn_compare_ai.setEnabled(True)
        self.btn_compare_ai.setText(self._t("btn_compare_ai"))
        self.compare_spinner.stop()
        self._last_cmp_candidates = candidates
        self._last_cmp_track_idx = track_idx

        self.cmp_src_title_lbl.setText(str(src.get("title") or "-"))
        src_dur = _format_duration(int(src.get("duration_sec") or 0)) or "—"
        src_meta = " · ".join(p for p in [str(src.get("artist") or ""), str(src.get("album") or ""), src_dur] if p)
        self.cmp_src_meta_lbl.setText(src_meta)

        rec_idx = result.recommended_index if 0 <= result.recommended_index < len(candidates) else 0
        chosen = candidates[rec_idx]
        self._prematched_urls[track_idx] = chosen["url"]
        self._update_cmp_youtube_card(chosen)

        self.cmp_verdict_badge.setText(f"{result.verdict} · {self._t('cmp_confidence', pct=result.confidence)}")
        self.cmp_summary_lbl.setText(
            f"{result.summary}  ({result.title_match} · {result.artist_channel_match} · Δ {result.duration_delta})"
        )

        self.cmp_candidates_list.clear()
        for c in candidates:
            dur = _format_duration(int(c.get("duration_sec") or 0)) or "—"
            prefix = "★ " if c["index"] == rec_idx else "   "
            item = QListWidgetItem(f"{prefix}{c['title']}  —  {c['channel']}  ({dur})")
            item.setData(Qt.UserRole, c["index"])
            self.cmp_candidates_list.addItem(item)
            if c["index"] == rec_idx:
                self.cmp_candidates_list.setCurrentItem(item)

        self.comparison_panel.setVisible(True)
        self.preview_section.setExpanded(True)
        self._append_log("SUCCESS", "AI-MATCH", f"[{result.provider}] {result.verdict} ({result.confidence}%): {chosen['title']}")

    def _update_cmp_youtube_card(self, cand: dict) -> None:
        self.cmp_yt_title_lbl.setText(str(cand.get("title") or "-"))
        dur = _format_duration(int(cand.get("duration_sec") or 0)) or "—"
        views = cand.get("views") or 0
        views_txt = f"{views:,} views" if views else ""
        meta = " · ".join(p for p in [str(cand.get("channel") or ""), dur, views_txt] if p)
        self.cmp_yt_meta_lbl.setText(meta)

    def _on_cmp_candidate_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.UserRole)
        if idx is None or not (0 <= int(idx) < len(self._last_cmp_candidates)):
            return
        cand = self._last_cmp_candidates[int(idx)]
        self._prematched_urls[self._last_cmp_track_idx] = cand["url"]
        self._update_cmp_youtube_card(cand)
        self._append_log("INFO", "AI-MATCH", f"Selected candidate #{int(idx)+1}: {cand['title']}")

    def _on_cmp_failed(self, err: str) -> None:
        self.btn_compare_ai.setEnabled(True)
        self.btn_compare_ai.setText(self._t("btn_compare_ai"))
        self.compare_spinner.stop()
        self.info_bar.showMessage(err, severity="warning")
        self._append_log("ERROR", "AI-MATCH", f"Comparison failed: {err}")

    def _on_inspect_failed(self, _url: str, err: str) -> None:
        self.btn_fetch.setEnabled(True)
        self.btn_fetch.setText(self._t("btn_fetch"))
        self.inspect_spinner.stop()
        self.info_bar.showMessage(self._t("msg_fetch_err", err=err), severity="warning")
        self._append_log("ERROR", "NETWORK", f"Info fetch error: {err}")

    def _start_download(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            self.info_bar.showMessage(self._t("msg_enter_url"), severity="warning")
            return

        selected_indices: list[int] | None = None
        if (
            self._last_preview is not None
            and self._last_preview.is_playlist
            and self._last_preview_url == url
            and self._playlist_checks
        ):
            selected_indices = [idx for idx, cb in self._playlist_checks if cb.isChecked()]
            if not selected_indices:
                self.info_bar.showMessage(self._t("msg_select_one"), severity="warning")
                return

        self._save_ui_to_config()
        self._cancel_event.clear()
        self.info_bar.setExpanded(False)
        self.btn_download.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.dl_spinner.start()
        self.progress_bar.setValue(0)
        self.progress_bar.setIndeterminate(True)
        self._set_status("status_starting")
        self.speed_eta_lbl.setText("")
        self._append_log("INFO", "SYSTEM", f"Queued download: {url}")

        thread = QThread()
        worker = DownloadWorker(
            url,
            self.cfg,
            self._cancel_event,
            selected_indices=selected_indices,
            ai_api_key=self.ai_key_input.text().strip(),
            prematched_urls=dict(self._prematched_urls),
        )
        self._dl_thread = _track_thread(thread, worker)
        self._dl_worker = worker
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_dl_progress)
        worker.log.connect(self._append_log)
        worker.finished.connect(self._on_dl_finished)
        worker.cancelled.connect(self._on_dl_cancelled)
        worker.failed.connect(self._on_dl_failed)
        for sig in (worker.finished, worker.cancelled, worker.failed):
            sig.connect(thread.quit)
        thread.start()

    def _cancel_download(self) -> None:
        self._cancel_event.set()
        self._set_status("status_cancelling")
        self.btn_cancel.setEnabled(False)
        self._append_log("WARN", "SYSTEM", "Cancellation requested by user.")

    def _on_dl_progress(self, pct: float, status: str, speed: str, eta: str) -> None:
        val = int(max(0, min(100, pct)))
        if val > 2:
            self.progress_bar.setIndeterminate(False)
        self.progress_bar.setValue(val)
        self._status_state = ("", {})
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
        self._set_status("status_completed", n=len(files))
        self.info_bar.showMessage(
            self._t("msg_saved", n=len(files), dir=self.cfg.download_dir),
            severity="success",
            action_text=self._t("btn_open_folder"),
        )
        for f in files:
            self._append_log("SUCCESS", "SYSTEM", f"Saved: {f}")
            self._add_history_item(Path(f))

    def _on_dl_cancelled(self) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.dl_spinner.stop()
        self.progress_bar.setIndeterminate(False)
        self.speed_eta_lbl.setText("")
        self._set_status("status_cancelled")
        self.info_bar.showMessage(self._t("msg_cancelled"), severity="info")
        self._append_log("WARN", "SYSTEM", "Download cancelled.")

    def _on_dl_failed(self, err: str) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.setEnabled(True)
        self.dl_spinner.stop()
        self.progress_bar.setIndeterminate(False)
        self.speed_eta_lbl.setText("")
        self._set_status("status_failed")
        self.info_bar.showMessage(self._t("msg_failed", err=err), severity="error")
        self._append_log("ERROR", "SYSTEM", f"Download failed: {err}")
        if not self.log_section.isExpanded():
            self._toggle_log_drawer()

    # --- Advanced Activity Log Helpers ---

    def _on_log_verbose_toggled(self, _checked: bool) -> None:
        self._save_ui_to_config()
        self._rerender_logs()

    def _record_matches_filter(self, level: str, stage: str, msg: str) -> bool:
        if level == "DEBUG" and not self.tog_log_verbose.isChecked():
            return False
        min_mode = str(self.log_level_combo.currentData() or "all")
        if min_mode == "info" and level == "DEBUG":
            return False
        if min_mode == "warn" and level not in ("WARN", "ERROR"):
            return False
        q = self.log_filter_input.text().strip().lower()
        if q:
            hay = f"{level} {stage} {msg}".lower()
            if q not in hay:
                return False
        return True

    def _format_log_html(self, ts: str, level: str, stage: str, msg: str) -> str:
        p = PALETTES.get(self.theme_mode, PALETTES["dark"])
        level_colors = {
            "DEBUG": p["text_muted"],
            "INFO": p["accent"],
            "SUCCESS": p["success"],
            "WARN": p["warning"],
            "ERROR": p["danger"],
        }
        lvl_col = level_colors.get(level, p["text_sec"])
        ts_col = p["text_muted"]
        stg_col = p["text_sec"]
        msg_col = p["text"] if level != "DEBUG" else p["text_sec"]

        return (
            f'<div style="margin: 1px 0; white-space: pre-wrap;">'
            f'<span style="color:{ts_col};">[{html.escape(ts)}]</span> '
            f'<span style="color:{lvl_col}; font-weight:700;">[{html.escape(level):<7}]</span> '
            f'<span style="color:{stg_col}; font-weight:600;">[{html.escape(stage)}]</span> '
            f'<span style="color:{msg_col};">{html.escape(msg)}</span>'
            f"</div>"
        )

    def _append_log(self, level: str, stage: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        lvl = (level or "INFO").upper()
        stg = (stage or "SYSTEM").upper()
        msg = str(message or "").strip()
        if not msg:
            return

        self._log_records.append((ts, lvl, stg, msg))
        if len(self._log_records) > 2000:
            self._log_records = self._log_records[-2000:]

        self._update_log_stats_badge()

        if self._record_matches_filter(lvl, stg, msg):
            cursor = self.log_box.textCursor()
            cursor.movePosition(QTextCursor.End)
            cursor.insertHtml(self._format_log_html(ts, lvl, stg, msg))
            cursor.insertBlock()
            if self.tog_log_autoscroll.isChecked():
                sb = self.log_box.verticalScrollBar()
                sb.setValue(sb.maximum())

    def _rerender_logs(self) -> None:
        self.log_box.clear()
        chunks = [
            self._format_log_html(ts, lvl, stg, msg)
            for ts, lvl, stg, msg in self._log_records
            if self._record_matches_filter(lvl, stg, msg)
        ]
        if chunks:
            self.log_box.setHtml("".join(chunks))
            if self.tog_log_autoscroll.isChecked():
                sb = self.log_box.verticalScrollBar()
                sb.setValue(sb.maximum())

    def _update_log_stats_badge(self) -> None:
        total = len(self._log_records)
        errs = sum(1 for _, lvl, _, _ in self._log_records if lvl == "ERROR")
        if errs:
            self.log_stats_badge.setText(self._t("log_events_errors", n=total, err=errs))
        else:
            self.log_stats_badge.setText(self._t("log_events_count", n=total))

    def _plain_log_text(self) -> str:
        return "\n".join(
            f"[{ts}] [{lvl}] [{stg}] {msg}"
            for ts, lvl, stg, msg in self._log_records
            if self._record_matches_filter(lvl, stg, msg)
        )

    def _copy_logs(self) -> None:
        text = self._plain_log_text()
        if text:
            QApplication.clipboard().setText(text)
            self.info_bar.showMessage(self._t("log_copied"), severity="info")

    def _export_logs(self) -> None:
        default_name = f"streamvault-log-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
        target, _ = QFileDialog.getSaveFileName(
            self,
            self._t("log_export"),
            str(Path(self.cfg.download_dir) / default_name),
            "Log Files (*.log *.txt);;All Files (*)",
        )
        if target:
            all_lines = "\n".join(
                f"[{ts}] [{lvl}] [{stg}] {msg}" for ts, lvl, stg, msg in self._log_records
            )
            Path(target).write_text(all_lines, encoding="utf-8")

    def _clear_logs(self) -> None:
        self._log_records.clear()
        self.log_box.clear()
        self._update_log_stats_badge()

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

        btn_folder = FluentButton(self._t("btn_folder"), icon_name="folder")
        btn_folder.clicked.connect(lambda: _open_local_path(filepath.parent) if filepath.parent.exists() else None)
        btn_open = FluentButton(self._t("btn_open_file"), icon_name="external")
        btn_open.clicked.connect(lambda: _open_local_path(filepath) if filepath.exists() else None)
        row.addWidget(btn_folder)
        row.addWidget(btn_open)

        self.history_container.insertWidget(0, card)
        self._history_entries.append((card, btn_folder, btn_open))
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
        group.finished.connect(
            lambda: (
                card.setGraphicsEffect(None),
                self._active_item_anims.remove(group) if group in self._active_item_anims else None,
            )
        )
        self._active_item_anims.append(group)
        group.start()

    def _clear_history(self) -> None:
        for card, _, _ in self._history_entries:
            self.history_container.removeWidget(card)
            card.deleteLater()
        self._history_entries.clear()
        self.btn_clear_history.setVisible(False)
        self.history_empty_card.setVisible(True)

    def _repair_from_release(self) -> None:
        self._repair_win = UpdateWindow(cfg=self.cfg, force_repair=True, on_continue=None)
        self._repair_win.setWindowModality(Qt.ApplicationModal)
        self._repair_win.show()

    def closeEvent(self, event) -> None:
        self._cancel_event.set()
        if self._repair_win is not None:
            try:
                if self._repair_win.isVisible():
                    self._repair_win.close()
            except RuntimeError:
                pass
            self._repair_win = None
        super().closeEvent(event)


def main() -> None:
    _install_crash_handlers()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    cfg = AppConfig.load()

    main_holder: list[StreamVaultApp] = []

    def _launch_main() -> None:
        if main_holder:
            return
        try:
            win = StreamVaultApp()
            main_holder.append(win)
            win.show()
        except Exception:
            sys.excepthook(*sys.exc_info())
            app.quit()
        finally:
            app.setQuitOnLastWindowClosed(True)

    updater = UpdateWindow(cfg=cfg, force_repair=False, on_continue=_launch_main)
    updater.show()
    exit_code = app.exec()
    _shutdown_active_threads()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
