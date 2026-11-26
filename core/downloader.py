"""YouTube & Spotify download engine powered by yt-dlp and ffmpeg."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yt_dlp

from core.config import AppConfig, find_binary
from core.spotify_resolver import SpotifyTrack, is_spotify_url, resolve_spotify_url

ProgressCallback = Callable[[float, str, str, str], None]
LogCallback = Callable[[str], None]


@dataclass
class MediaPreview:
    source: str  # "spotify" or "youtube"
    title: str
    subtitle: str
    thumbnail_url: str = ""
    duration_sec: int = 0
    is_playlist: bool = False
    item_count: int = 1
    spotify_tracks: list[SpotifyTrack] | None = None


class DownloadCancelled(Exception):
    """Raised when the user cancels an active download."""


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", name).strip()
    return cleaned or "download"


def _ffmpeg_location_arg() -> str | None:
    ffmpeg = find_binary("ffmpeg")
    if ffmpeg:
        return str(Path(ffmpeg).parent)
    return None


def inspect_url(url: str) -> MediaPreview:
    """Fetch metadata preview for a YouTube or Spotify URL."""
    clean_url = url.strip()
    if not clean_url:
        raise ValueError("Please enter a valid YouTube or Spotify URL.")

    if is_spotify_url(clean_url):
        col = resolve_spotify_url(clean_url)
        return MediaPreview(
            source="spotify",
            title=col.title,
            subtitle=col.subtitle,
            thumbnail_url=col.cover_url,
            is_playlist=col.kind in ("album", "playlist"),
            item_count=len(col.tracks),
            spotify_tracks=col.tracks,
        )

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(clean_url, download=False)

    if not info:
        raise ValueError("Could not retrieve media information from this URL.")

    is_pl = info.get("_type") == "playlist" or "entries" in info
    entries = list(info.get("entries") or []) if is_pl else []
    thumb = info.get("thumbnail") or ""
    if not thumb and info.get("thumbnails"):
        thumb = info["thumbnails"][-1].get("url", "")

    uploader = info.get("uploader") or info.get("channel") or "YouTube"
    if is_pl:
        subtitle = f"Playlist · {len(entries)} items · {uploader}"
    else:
        subtitle = uploader

    return MediaPreview(
        source="youtube",
        title=info.get("title") or "YouTube Media",
        subtitle=subtitle,
        thumbnail_url=thumb,
        duration_sec=int(info.get("duration") or 0),
        is_playlist=is_pl,
        item_count=max(1, len(entries)) if is_pl else 1,
    )


def _format_bytes_speed(speed: float | None) -> str:
    if not speed:
        return ""
    if speed >= 1024 * 1024:
        return f"{speed / (1024 * 1024):.1f} MB/s"
    return f"{speed / 1024:.0f} KB/s"


def _format_eta(eta: int | float | None) -> str:
    if eta is None:
        return ""
    eta_int = max(0, int(eta))
    mins, secs = divmod(eta_int, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _build_video_format_selector(cfg: AppConfig) -> str:
    q = cfg.video_quality
    if q == "Best":
        return "bestvideo+bestaudio/best"
    height = q.rstrip("p")
    return f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"


def _transcode_video_if_needed(
    filepath: Path,
    cfg: AppConfig,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
) -> Path:
    """Apply H.264/H.265 codec or CRF compression when requested."""
    needs_reencode = cfg.codec in ("h264", "h265") or cfg.compression_crf != 23
    if not needs_reencode or not filepath.is_file():
        return filepath

    ffmpeg = find_binary("ffmpeg")
    if not ffmpeg:
        on_log("FFmpeg not found; skipping custom codec/compression pass.")
        return filepath

    target_ext = f".{cfg.video_format}"
    temp_out = filepath.with_name(f"{filepath.stem}.sv_tmp{target_ext}")

    if cfg.video_format == "webm":
        vcodec = "libvpx-vp9" if cfg.codec == "auto" else ("libx265" if cfg.codec == "h265" else "libx264")
        acodec = "libopus"
    else:
        vcodec = "libx265" if cfg.codec == "h265" else "libx264"
        acodec = "aac"

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(filepath),
        "-c:v",
        vcodec,
        "-crf",
        str(cfg.compression_crf),
        "-preset",
        "medium",
    ]
    if vcodec == "libx265":
        cmd += ["-tag:v", "hvc1"]
    cmd += ["-c:a", acodec, "-b:a", "192k", str(temp_out)]

    on_progress(92.0, f"Optimizing ({vcodec}, CRF {cfg.compression_crf})...", "", "")
    on_log(f"Running FFmpeg optimization: {vcodec} CRF={cfg.compression_crf}")

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=creationflags,
    )
    while proc.poll() is None:
        if cancel_event.is_set():
            proc.terminate()
            if temp_out.exists():
                temp_out.unlink(missing_ok=True)
            raise DownloadCancelled("Download cancelled during optimization.")
        cancel_event.wait(0.25)

    if proc.returncode != 0:
        if temp_out.exists():
            temp_out.unlink(missing_ok=True)
        err = proc.stderr.read() if proc.stderr else ""
        raise RuntimeError(f"FFmpeg compression failed (exit {proc.returncode}): {err[-300:]}")

    final_path = filepath.with_suffix(target_ext)
    filepath.unlink(missing_ok=True)
    if final_path.exists():
        final_path.unlink(missing_ok=True)
    temp_out.rename(final_path)
    return final_path


def download_media(
    url: str,
    cfg: AppConfig,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
) -> list[Path]:
    """Download a YouTube or Spotify URL according to AppConfig."""
    out_dir = Path(cfg.download_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_dir = _ffmpeg_location_arg()
    if not ffmpeg_dir:
        on_log("Warning: FFmpeg was not detected. Some conversions may be unavailable.")

    if is_spotify_url(url):
        return _download_spotify(url, out_dir, cfg, ffmpeg_dir, on_progress, on_log, cancel_event)
    return _download_youtube(url, out_dir, cfg, ffmpeg_dir, on_progress, on_log, cancel_event)


def _download_youtube(
    url: str,
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
) -> list[Path]:
    downloaded_files: list[Path] = []

    def hook(d: dict) -> None:
        if cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user.")
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done / total * 90.0) if total > 0 else 0.0
            speed = _format_bytes_speed(d.get("speed"))
            eta = _format_eta(d.get("eta"))
            filename = Path(d.get("filename") or "").name
            on_progress(pct, f"Downloading {filename}", speed, eta)
        elif status == "finished":
            fname = d.get("filename")
            if fname:
                downloaded_files.append(Path(fname))
            on_progress(90.0, "Processing media...", "", "")

    ydl_opts: dict = {
        "outtmpl": str(out_dir / "%(title)s.%(ext)s"),
        "noplaylist": not cfg.allow_playlists,
        "progress_hooks": [hook],
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
    }
    if ffmpeg_dir:
        ydl_opts["ffmpeg_location"] = ffmpeg_dir

    postprocessors: list[dict] = []

    if cfg.mode == "audio":
        ydl_opts["format"] = "bestaudio/best"
        quality = "0" if cfg.audio_quality == "Best" else cfg.audio_quality
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": cfg.audio_format,
                "preferredquality": quality,
            }
        )
        if cfg.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata"})
        if cfg.embed_thumbnail and cfg.audio_format in ("mp3", "m4a", "flac", "opus"):
            ydl_opts["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})
    else:
        ydl_opts["format"] = _build_video_format_selector(cfg)
        ydl_opts["merge_output_format"] = cfg.video_format
        if cfg.codec == "h264":
            ydl_opts["format_sort"] = ["vcodec:h264", "acodec:m4a"]
        elif cfg.codec == "h265":
            ydl_opts["format_sort"] = ["vcodec:h265", "acodec:m4a"]
        if cfg.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata"})
        if cfg.embed_thumbnail and cfg.video_format in ("mp4", "mkv"):
            ydl_opts["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})
        if cfg.download_subtitles:
            ydl_opts["writesubtitles"] = True
            ydl_opts["subtitleslangs"] = ["en"]

    if postprocessors:
        ydl_opts["postprocessors"] = postprocessors

    on_progress(2.0, "Fetching YouTube stream info...", "", "")
    on_log(f"Starting YouTube download ({cfg.mode}, {cfg.video_format if cfg.mode == 'video' else cfg.audio_format})")

    final_outputs: list[Path] = []

    def pp_hook(d: dict) -> None:
        if d.get("status") == "finished":
            fp = d.get("info_dict", {}).get("filepath")
            if fp:
                final_outputs.append(Path(fp))

    ydl_opts["postprocessor_hooks"] = [pp_hook]

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    results = final_outputs or downloaded_files
    unique_results = list(dict.fromkeys(p for p in results if p.exists()))

    if cfg.mode == "video":
        processed: list[Path] = []
        for path in unique_results:
            processed.append(_transcode_video_if_needed(path, cfg, on_progress, on_log, cancel_event))
        unique_results = processed

    on_progress(100.0, "Completed", "", "")
    return unique_results


def _download_spotify(
    url: str,
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
) -> list[Path]:
    on_progress(2.0, "Resolving Spotify metadata...", "", "")
    col = resolve_spotify_url(url)
    tracks = col.tracks if cfg.allow_playlists else col.tracks[:1]
    total_tracks = len(tracks)
    on_log(f"Resolved {total_tracks} Spotify track(s): {col.title}")

    target_dir = out_dir / _sanitize_filename(col.title) if col.kind in ("album", "playlist") and total_tracks > 1 else out_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    quality = "0" if cfg.audio_quality == "Best" else cfg.audio_quality
    saved_files: list[Path] = []

    for idx, track in enumerate(tracks, start=1):
        if cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user.")

        base_pct = ((idx - 1) / total_tracks) * 100.0
        span = 100.0 / total_tracks
        safe_name = _sanitize_filename(track.display_name)

        def hook(d: dict) -> None:
            if cancel_event.is_set():
                raise DownloadCancelled("Cancelled by user.")
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                frac = (done / total) if total > 0 else 0.0
                pct = base_pct + frac * span * 0.9
                on_progress(
                    pct,
                    f"[{idx}/{total_tracks}] {track.display_name}",
                    _format_bytes_speed(d.get("speed")),
                    _format_eta(d.get("eta")),
                )

        postprocessors: list[dict] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": cfg.audio_format,
                "preferredquality": quality,
            }
        ]
        if cfg.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata"})
        if cfg.embed_thumbnail and cfg.audio_format in ("mp3", "m4a", "flac", "opus"):
            postprocessors.append({"key": "EmbedThumbnail"})

        ydl_opts: dict = {
            "format": "bestaudio/best",
            "outtmpl": str(target_dir / f"{safe_name}.%(ext)s"),
            "default_search": "ytsearch1",
            "progress_hooks": [hook],
            "postprocessors": postprocessors,
            "writethumbnail": cfg.embed_thumbnail,
            "quiet": True,
            "no_warnings": True,
            "windowsfilenames": True,
        }
        if ffmpeg_dir:
            ydl_opts["ffmpeg_location"] = ffmpeg_dir

        on_progress(base_pct, f"[{idx}/{total_tracks}] Searching: {track.display_name}", "", "")
        on_log(f"Downloading Spotify track {idx}/{total_tracks}: {track.display_name}")

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([track.search_query])

        expected = target_dir / f"{safe_name}.{cfg.audio_format}"
        if expected.exists():
            saved_files.append(expected)

    on_progress(100.0, f"Completed {total_tracks} track(s)", "", "")
    return saved_files
