from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

APP_NAME = "StreamVault"
APP_VERSION = "1.2.0"
APP_PUBLISHER = "StreamVault"


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    path = Path(appdata) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_default_install_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs" / APP_NAME


def get_default_download_dir() -> Path:
    dl = Path.home() / "Downloads" / APP_NAME
    dl.mkdir(parents=True, exist_ok=True)
    return dl


def find_binary(name: str) -> str | None:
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
    theme: str = "dark"
    language: str = "default"
    download_dir: str = ""
    download_settings_tier: str = "default"  # "default" or "advanced"
    auto_detect_enabled: bool = True
    mode: str = "video"
    video_format: str = "mp4"
    audio_format: str = "mp3"
    video_quality: str = "1080p"
    audio_quality: str = "320"
    codec: str = "auto"
    compression_crf: int = 23
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    search_style: str = "strict"  # "simple" or "strict"
    strict_spotify_match: bool = True
    log_verbose: bool = False

    def __post_init__(self) -> None:
        if not self.download_dir:
            self.download_dir = str(get_default_download_dir())
        if self.download_settings_tier not in ("default", "advanced"):
            self.download_settings_tier = "default"
        if self.search_style not in ("simple", "strict"):
            self.search_style = "strict" if self.strict_spotify_match else "simple"
        self.strict_spotify_match = self.search_style == "strict"

    def effective_download_config(self, is_spotify: bool = False) -> "AppConfig":
        """Return balanced default settings when in 'default' tier, or full custom settings in 'advanced'."""
        if self.download_settings_tier == "advanced":
            return self
        return AppConfig(
            theme=self.theme,
            language=self.language,
            download_dir=self.download_dir,
            download_settings_tier="default",
            auto_detect_enabled=self.auto_detect_enabled,
            mode="audio" if is_spotify else "video",
            video_format="mp4",
            audio_format="mp3",
            video_quality="1080p",
            audio_quality="320",
            codec="auto",
            compression_crf=23,
            embed_thumbnail=True,
            embed_metadata=True,
            search_style="strict",
            strict_spotify_match=True,
            log_verbose=self.log_verbose,
        )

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
                if "search_style" not in raw and "strict_spotify_match" in raw:
                    filtered["search_style"] = "strict" if raw["strict_spotify_match"] else "simple"
                elif filtered.get("search_style") == "ai-assisted":
                    filtered["search_style"] = "strict"
                return cls(**filtered)
            except Exception:
                pass
        cfg = cls()
        cfg.save()
        return cfg

    def save(self) -> None:
        self.strict_spotify_match = self.search_style == "strict"
        path = self.config_path()
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
