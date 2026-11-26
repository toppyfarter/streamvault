"""Persistent configuration and binary path resolution for StreamVault."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

APP_NAME = "StreamVault"
APP_VERSION = "1.0.0"
APP_PUBLISHER = "StreamVault"


def get_app_dir() -> Path:
    """Return the directory where the application (or frozen exe) resides."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Return %APPDATA%\\StreamVault for persistent config and logs."""
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    path = Path(appdata) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_default_install_dir() -> Path:
    """Return %LOCALAPPDATA%\\Programs\\StreamVault."""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs" / APP_NAME


def get_default_download_dir() -> Path:
    """Return ~/Downloads/StreamVault."""
    dl = Path.home() / "Downloads" / APP_NAME
    dl.mkdir(parents=True, exist_ok=True)
    return dl


def find_binary(name: str) -> str | None:
    """Locate a binary (ffmpeg, ffprobe, yt-dlp) in app bin/ first, then PATH."""
    exe_name = f"{name}.exe" if os.name == "nt" and not name.endswith(".exe") else name
    candidates = [
        get_app_dir() / "bin" / exe_name,
        get_default_install_dir() / "bin" / exe_name,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


@dataclass
class AppConfig:
    theme: str = "dark"  # "dark" or "light"
    download_dir: str = ""
    mode: str = "video"  # "video" or "audio"
    video_format: str = "mp4"  # "mp4", "mkv", "webm"
    audio_format: str = "mp3"  # "mp3", "m4a", "flac", "opus", "wav"
    video_quality: str = "1080p"  # "Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"
    audio_quality: str = "320"  # "Best", "320", "256", "192", "128", "96"
    codec: str = "auto"  # "auto", "h264", "h265"
    compression_crf: int = 23  # 16 (highest quality/largest) .. 34 (max compression/smallest)
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    download_subtitles: bool = False
    allow_playlists: bool = True

    def __post_init__(self) -> None:
        if not self.download_dir:
            self.download_dir = str(get_default_download_dir())

    @classmethod
    def config_path(cls) -> Path:
        return get_data_dir() / "config.json"

    @classmethod
    def load(cls) -> "AppConfig":
        path = cls.config_path()
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                valid_fields = {f for f in cls.__dataclass_fields__}
                filtered = {k: v for k, v in raw.items() if k in valid_fields}
                return cls(**filtered)
            except Exception:
                pass
        cfg = cls()
        cfg.save()
        return cfg

    def save(self) -> None:
        path = self.config_path()
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
