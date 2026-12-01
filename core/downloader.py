from __future__ import annotations

import base64
import collections
import io
import os
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from PIL import Image
import yt_dlp

from core.config import AppConfig, find_binary
from core.spotify_resolver import SpotifyTrack, is_spotify_url, resolve_spotify_url

ProgressCallback = Callable[[float, str, str, str], None]
# (level, stage, message) where level in {"DEBUG", "INFO", "SUCCESS", "WARN", "ERROR"}
LogCallback = Callable[[str, str, str], None]

NOISE_KEYWORDS = (
    "remix",
    "cover",
    "karaoke",
    "instrumental",
    "nightcore",
    "sped up",
    "slowed",
    "reverb",
    "reaction",
    "tutorial",
    "live at",
    "live from",
    "1 hour",
    "8d audio",
    "mashup",
    "parody",
)


@dataclass
class PlaylistEntry:
    index: int  # 1-based index
    title: str
    subtitle: str = ""
    duration_sec: int = 0
    url: str = ""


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
    entries: list[PlaylistEntry] | None = None


class DownloadCancelled(Exception):
    """Raised when the user cancels an active download."""


class _YdlLogger:
    """Routes yt-dlp internal messages into the structured Activity Log."""

    def __init__(self, on_log: LogCallback) -> None:
        self._on_log = on_log

    def debug(self, msg: str) -> None:
        text = str(msg or "").strip()
        if not text:
            return
        # Skip raw percentage progress lines already handled by progress_hooks
        if text.startswith("[download]") and "%" in text and "ETA" in text:
            return
        if text.startswith("[debug]"):
            self._on_log("DEBUG", "YT-DLP", text[7:].strip())
        elif text.startswith("[ExtractAudio]") or text.startswith("[Merger]") or text.startswith("[Metadata]"):
            self._on_log("INFO", "FFMPEG", text)
        elif text.startswith("[EmbedThumbnail]") or text.startswith("[ThumbnailsConvertor]"):
            self._on_log("INFO", "TAGGER", text)
        else:
            self._on_log("DEBUG", "YT-DLP", text)

    def info(self, msg: str) -> None:
        text = str(msg or "").strip()
        if text:
            self._on_log("INFO", "YT-DLP", text)

    def warning(self, msg: str) -> None:
        text = str(msg or "").strip()
        if text:
            self._on_log("WARN", "YT-DLP", text)

    def error(self, msg: str) -> None:
        text = str(msg or "").strip()
        if text:
            self._on_log("ERROR", "YT-DLP", text)


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", name).strip()
    return cleaned or "download"


def _ffmpeg_location_arg() -> str | None:
    ffmpeg = find_binary("ffmpeg")
    if ffmpeg:
        return str(Path(ffmpeg).parent)
    return None


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _core_title(title: str) -> str:
    stripped = re.sub(
        r"\s*[\(\[]\s*(?:feat\.?|ft\.?|with|remaster(?:ed)?|official.*|audio|lyric.*|video)\b[^\)\]]*[\)\]]",
        "",
        title or "",
        flags=re.IGNORECASE,
    )
    return _norm(stripped) or _norm(title)


def inspect_url(url: str) -> MediaPreview:
    """Fetch metadata preview for a YouTube or Spotify URL and auto-detect playlists."""
    clean_url = url.strip()
    if not clean_url:
        raise ValueError("Please enter a valid YouTube or Spotify URL.")

    if is_spotify_url(clean_url):
        col = resolve_spotify_url(clean_url)
        is_pl = col.kind in ("album", "playlist")
        entries: list[PlaylistEntry] | None = None
        if is_pl:
            entries = [
                PlaylistEntry(
                    index=idx,
                    title=t.title,
                    subtitle=t.artist,
                    duration_sec=int(t.duration_ms / 1000) if t.duration_ms else 0,
                    url=t.track_url,
                )
                for idx, t in enumerate(col.tracks, start=1)
            ]
        return MediaPreview(
            source="spotify",
            title=col.title,
            subtitle=col.subtitle,
            thumbnail_url=col.cover_url,
            is_playlist=is_pl,
            item_count=len(col.tracks),
            spotify_tracks=col.tracks,
            entries=entries,
        )

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(clean_url, download=False)

    if not info:
        raise ValueError("Could not retrieve media information from this URL.")

    is_pl = info.get("_type") == "playlist" or "entries" in info
    raw_entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)] if is_pl else []
    playlist_entries: list[PlaylistEntry] | None = None
    if is_pl and raw_entries:
        playlist_entries = []
        for idx, entry in enumerate(raw_entries, start=1):
            e_url = str(entry.get("webpage_url") or entry.get("url") or "")
            if e_url and not e_url.startswith("http"):
                e_url = f"https://www.youtube.com/watch?v={e_url}"
            playlist_entries.append(
                PlaylistEntry(
                    index=idx,
                    title=str(entry.get("title") or f"Item {idx}"),
                    subtitle=str(entry.get("uploader") or entry.get("channel") or ""),
                    duration_sec=int(entry.get("duration") or 0),
                    url=e_url,
                )
            )

    thumb = info.get("thumbnail") or ""
    if not thumb and info.get("thumbnails"):
        thumb = info["thumbnails"][-1].get("url", "")
    if not thumb and raw_entries:
        first = raw_entries[0]
        thumb = first.get("thumbnail") or ""
        if not thumb and first.get("thumbnails"):
            thumb = first["thumbnails"][-1].get("url", "")

    uploader = info.get("uploader") or info.get("channel") or "YouTube"
    if is_pl:
        subtitle = f"Playlist · {len(raw_entries)} items · {uploader}"
    else:
        subtitle = uploader

    return MediaPreview(
        source="youtube",
        title=info.get("title") or "YouTube Media",
        subtitle=subtitle,
        thumbnail_url=thumb,
        duration_sec=int(info.get("duration") or 0),
        is_playlist=is_pl and bool(raw_entries),
        item_count=max(1, len(raw_entries)) if is_pl else 1,
        entries=playlist_entries,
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


def _probe_duration_seconds(filepath: Path) -> float:
    ffprobe = find_binary("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        out = subprocess.check_output(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(filepath),
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
            creationflags=creationflags,
        )
        return float(out.strip() or 0.0)
    except Exception:
        return 0.0


def _parse_ffmpeg_time(line: str) -> float | None:
    m = re.search(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", line)
    if not m:
        return None
    hrs, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return hrs * 3600.0 + mins * 60.0 + secs


def _to_baseline_jpeg(raw_bytes: bytes) -> tuple[bytes, int, int] | None:
    """Convert any image (WebP/PNG/AVIF/JPEG) to non-progressive baseline RGB JPEG for Windows 10."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                bg = Image.new("RGB", img.size, (0, 0, 0))
                rgba = img.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg
            elif img.mode != "RGB":
                rgb = img.convert("RGB")
            else:
                rgb = img.copy()

            if max(rgb.width, rgb.height) > 1400:
                rgb.thumbnail((1400, 1400), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=92, progressive=False, optimize=True)
            return buf.getvalue(), rgb.width, rgb.height
    except Exception:
        return None


def _cleanup_sidecar_thumbnails(filepath: Path) -> None:
    """Remove leftover yt-dlp thumbnail sidecar files next to the media output."""
    for ext in (".webp", ".jpg", ".jpeg", ".png", ".avif"):
        sidecar = filepath.with_suffix(ext)
        if sidecar != filepath and sidecar.is_file():
            sidecar.unlink(missing_ok=True)


def _find_sidecar_thumbnail_bytes(filepath: Path) -> bytes | None:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        cand = filepath.with_suffix(ext)
        if cand.is_file():
            try:
                return cand.read_bytes()
            except OSError:
                pass
    return None


def _extract_existing_mp4_cover(filepath: Path) -> bytes | None:
    try:
        mp4 = MP4(str(filepath))
        covr = mp4.get("covr")
        if covr:
            return bytes(covr[0])
    except Exception:
        pass
    return None


def _ensure_windows_thumbnail_embedded(
    filepath: Path,
    thumb_bytes: bytes | None,
    thumb_url: str,
    on_log: LogCallback,
) -> None:
    """Guarantee Windows 10-compatible cover art embedding (ID3v2.3 / MP4 covr / FLAC / Opus / MKV)."""
    if not filepath.is_file():
        return

    raw = thumb_bytes or _find_sidecar_thumbnail_bytes(filepath)
    if not raw and thumb_url:
        try:
            on_log("DEBUG", "TAGGER", f"Fetching cover image from {thumb_url}")
            resp = requests.get(thumb_url, timeout=12)
            if resp.ok:
                raw = resp.content
        except Exception as exc:
            on_log("WARN", "TAGGER", f"Could not fetch thumbnail image: {exc}")

    if not raw:
        _cleanup_sidecar_thumbnails(filepath)
        return

    converted = _to_baseline_jpeg(raw)
    if not converted:
        on_log("WARN", "TAGGER", f"Could not decode thumbnail image for {filepath.name}")
        _cleanup_sidecar_thumbnails(filepath)
        return

    jpg_bytes, width, height = converted
    ext = filepath.suffix.lower()

    try:
        if ext == ".mp3":
            try:
                tags = ID3(str(filepath))
            except ID3NoHeaderError:
                tags = ID3()
            tags.delall("APIC")
            tags.add(
                APIC(
                    encoding=3,
                    mime="image/jpeg",
                    type=3,
                    desc="Cover",
                    data=jpg_bytes,
                )
            )
            # Windows 10 Explorer & Windows Media Player require ID3v2.3 for MP3 artwork
            tags.save(str(filepath), v2_version=3)
            on_log("SUCCESS", "TAGGER", f"Embedded ID3v2.3 JPEG cover ({width}x{height}) -> {filepath.name}")

        elif ext in (".m4a", ".mp4"):
            mp4 = MP4(str(filepath))
            mp4["covr"] = [MP4Cover(jpg_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
            mp4.save()
            on_log("SUCCESS", "TAGGER", f"Embedded MP4 covr JPEG ({width}x{height}) -> {filepath.name}")

        elif ext == ".flac":
            flac = FLAC(str(filepath))
            flac.clear_pictures()
            pic = Picture()
            pic.type = 3
            pic.mime = "image/jpeg"
            pic.desc = "Cover"
            pic.width = width
            pic.height = height
            pic.depth = 24
            pic.data = jpg_bytes
            flac.add_picture(pic)
            flac.save()
            on_log("SUCCESS", "TAGGER", f"Embedded FLAC picture ({width}x{height}) -> {filepath.name}")

        elif ext == ".opus":
            ogg = OggOpus(str(filepath))
            pic = Picture()
            pic.type = 3
            pic.mime = "image/jpeg"
            pic.desc = "Cover"
            pic.width = width
            pic.height = height
            pic.depth = 24
            pic.data = jpg_bytes
            ogg["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
            ogg.save()
            on_log("SUCCESS", "TAGGER", f"Embedded Opus picture ({width}x{height}) -> {filepath.name}")

        elif ext == ".mkv":
            ffmpeg = find_binary("ffmpeg")
            if ffmpeg:
                with tempfile.TemporaryDirectory() as tmpdir:
                    cover_path = Path(tmpdir) / "cover.jpg"
                    cover_path.write_bytes(jpg_bytes)
                    tmp_mkv = filepath.with_name(f"{filepath.stem}.sv_cov.mkv")
                    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                    cmd = [
                        ffmpeg,
                        "-y",
                        "-i",
                        str(filepath),
                        "-map",
                        "0",
                        "-map",
                        "-0:t?",
                        "-c",
                        "copy",
                        "-attach",
                        str(cover_path),
                        "-metadata:s:t",
                        "mimetype=image/jpeg",
                        "-metadata:s:t",
                        "filename=cover.jpg",
                        str(tmp_mkv),
                    ]
                    proc = subprocess.run(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        text=True,
                        creationflags=creationflags,
                    )
                    if proc.returncode == 0 and tmp_mkv.is_file():
                        filepath.unlink(missing_ok=True)
                        tmp_mkv.rename(filepath)
                        on_log("SUCCESS", "TAGGER", f"Attached MKV cover.jpg ({width}x{height}) -> {filepath.name}")
                    else:
                        tmp_mkv.unlink(missing_ok=True)
                        on_log("WARN", "TAGGER", f"MKV cover attach returned {proc.returncode}")
    except Exception as exc:
        on_log("WARN", "TAGGER", f"Thumbnail embed fallback warning for {filepath.name}: {exc}")
    finally:
        _cleanup_sidecar_thumbnails(filepath)


def _transcode_video_if_needed(
    filepath: Path,
    cfg: AppConfig,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
) -> Path:
    """Apply H.264/H.265/VP9 codec or CRF compression when requested."""
    needs_reencode = cfg.codec in ("h264", "h265") or cfg.compression_crf != 23
    if not needs_reencode or not filepath.is_file():
        return filepath

    ffmpeg = find_binary("ffmpeg")
    if not ffmpeg:
        on_log("WARN", "FFMPEG", "FFmpeg not found; skipping custom codec/compression pass.")
        return filepath

    target_ext = f".{cfg.video_format}"
    temp_out = filepath.with_name(f"{filepath.stem}.sv_tmp{target_ext}")
    duration_sec = _probe_duration_seconds(filepath)

    # Preserve MP4 cover art before transcoding (FFmpeg transcode strips covr / attached_pic)
    preserved_cover = _extract_existing_mp4_cover(filepath) if filepath.suffix.lower() == ".mp4" else None

    # Ensure even pixel dimensions & 8-bit 4:2:0 compatibility; explicitly map main video + audio (skip attached_pic)
    vf_even = "scale=trunc(iw/2)*2:trunc(ih/2)*2"

    if cfg.video_format == "webm":
        vcodec = "libvpx-vp9"
        acodec = "libopus"
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(filepath),
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-vf",
            vf_even,
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            vcodec,
            "-b:v",
            "0",
            "-crf",
            str(cfg.compression_crf),
            "-deadline",
            "good",
            "-cpu-used",
            "2",
            "-row-mt",
            "1",
            "-c:a",
            acodec,
            "-b:a",
            "160k",
            str(temp_out),
        ]
    else:
        vcodec = "libx265" if cfg.codec == "h265" else "libx264"
        acodec = "aac"
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(filepath),
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-vf",
            vf_even,
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            vcodec,
            "-crf",
            str(cfg.compression_crf),
            "-preset",
            "medium",
        ]
        if vcodec == "libx265":
            cmd += ["-tag:v", "hvc1"]
        cmd += ["-c:a", acodec, "-b:a", "192k"]
        if cfg.video_format == "mp4":
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(temp_out))

    on_progress(91.0, f"Optimizing ({vcodec}, CRF {cfg.compression_crf})...", "", "")
    on_log("INFO", "FFMPEG", f"Transcoding {filepath.name} -> {vcodec} CRF={cfg.compression_crf}")
    on_log("DEBUG", "FFMPEG", "Command: " + " ".join(cmd))

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )

    stderr_tail: collections.deque[str] = collections.deque(maxlen=40)

    def _drain_stderr() -> None:
        if not proc.stderr:
            return
        for raw_line in proc.stderr:
            line = raw_line.strip()
            if line:
                stderr_tail.append(line)
                if duration_sec > 0:
                    t_sec = _parse_ffmpeg_time(line)
                    if t_sec is not None:
                        frac = min(1.0, max(0.0, t_sec / duration_sec))
                        pct = 91.0 + frac * 8.0
                        on_progress(
                            pct,
                            f"Optimizing ({vcodec}, CRF {cfg.compression_crf}) · {int(frac * 100)}%",
                            "",
                            "",
                        )

    reader = threading.Thread(target=_drain_stderr, daemon=True)
    reader.start()

    while proc.poll() is None:
        if cancel_event.is_set():
            proc.terminate()
            reader.join(timeout=2)
            if temp_out.exists():
                temp_out.unlink(missing_ok=True)
            raise DownloadCancelled("Download cancelled during optimization.")
        cancel_event.wait(0.2)

    reader.join(timeout=2)

    if proc.returncode != 0:
        if temp_out.exists():
            temp_out.unlink(missing_ok=True)
        err = "\n".join(stderr_tail)
        on_log("ERROR", "FFMPEG", f"FFmpeg failed (exit {proc.returncode}): {err[-350:]}")
        raise RuntimeError(f"FFmpeg compression failed (exit {proc.returncode}): {err[-350:]}")

    final_path = filepath.with_suffix(target_ext)
    if filepath.exists() and filepath != temp_out:
        filepath.unlink(missing_ok=True)
    if final_path.exists() and final_path != temp_out:
        final_path.unlink(missing_ok=True)
    temp_out.rename(final_path)
    on_log("SUCCESS", "FFMPEG", f"Optimization finished -> {final_path.name}")

    if preserved_cover and cfg.embed_thumbnail and cfg.video_format in ("mp4", "mkv"):
        _ensure_windows_thumbnail_embedded(final_path, preserved_cover, "", on_log)

    return final_path


def download_media(
    url: str,
    cfg: AppConfig,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
    selected_indices: list[int] | None = None,
    ai_api_key: str = "",
    prematched_urls: dict[int, str] | None = None,
) -> list[Path]:
    """Download a YouTube or Spotify URL according to AppConfig."""
    t_start = time.monotonic()
    out_dir = Path(cfg.download_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_dir = _ffmpeg_location_arg()
    if ffmpeg_dir:
        on_log("DEBUG", "SYSTEM", f"Using FFmpeg from {ffmpeg_dir}")
    else:
        on_log("WARN", "SYSTEM", "FFmpeg was not detected. Some conversions may be unavailable.")

    if is_spotify_url(url):
        results = _download_spotify(
            url,
            out_dir,
            cfg,
            ffmpeg_dir,
            on_progress,
            on_log,
            cancel_event,
            selected_indices,
            ai_api_key=ai_api_key,
            prematched_urls=prematched_urls,
        )
    else:
        results = _download_youtube(
            url, out_dir, cfg, ffmpeg_dir, on_progress, on_log, cancel_event, selected_indices
        )

    elapsed = time.monotonic() - t_start
    total_mb = sum(p.stat().st_size for p in results if p.is_file()) / (1024 * 1024)
    on_log(
        "SUCCESS",
        "SYSTEM",
        f"Completed {len(results)} file(s) ({total_mb:.1f} MB) in {elapsed:.1f}s",
    )
    return results


def _collect_paths_and_thumbs(info: dict | None, out: list[Path], thumb_map: dict[str, str]) -> None:
    if not isinstance(info, dict):
        return
    if "entries" in info and info["entries"]:
        for entry in info["entries"]:
            _collect_paths_and_thumbs(entry, out, thumb_map)
        return
    thumb = str(info.get("thumbnail") or "")
    if not thumb and info.get("thumbnails"):
        thumb = str(info["thumbnails"][-1].get("url") or "")
    for req in info.get("requested_downloads") or []:
        fp = req.get("filepath")
        if fp:
            out.append(Path(fp))
            if thumb:
                thumb_map[str(Path(fp))] = thumb
    fp = info.get("filepath") or info.get("_filename")
    if fp:
        out.append(Path(fp))
        if thumb:
            thumb_map[str(Path(fp))] = thumb


def _download_youtube(
    url: str,
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
    selected_indices: list[int] | None = None,
) -> list[Path]:
    downloaded_files: list[Path] = []
    thumb_map: dict[str, str] = {}

    def hook(d: dict) -> None:
        if cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user.")
        status = d.get("status")
        info_d = d.get("info_dict") or {}
        pl_idx = info_d.get("playlist_index")
        pl_cnt = info_d.get("n_entries") or info_d.get("playlist_count")
        prefix = f"[{pl_idx}/{pl_cnt}] " if pl_idx and pl_cnt else ""
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done / total * 90.0) if total > 0 else 0.0
            speed = _format_bytes_speed(d.get("speed"))
            eta = _format_eta(d.get("eta"))
            filename = Path(d.get("filename") or "").name
            on_progress(pct, f"{prefix}Downloading {filename}", speed, eta)
        elif status == "finished":
            fname = d.get("filename")
            if fname:
                downloaded_files.append(Path(fname))
                on_log("INFO", "YT-DLP", f"{prefix}Stream downloaded: {Path(fname).name}")
            on_progress(90.0, f"{prefix}Processing media...", "", "")

    ydl_opts: dict = {
        "outtmpl": str(out_dir / "%(title)s.%(ext)s"),
        "noplaylist": False,
        "progress_hooks": [hook],
        "logger": _YdlLogger(on_log),
        "quiet": True,
        "no_warnings": False,
        "windowsfilenames": True,
    }
    if selected_indices is not None:
        unique_idx = sorted(set(i for i in selected_indices if i > 0))
        if not unique_idx:
            raise ValueError("Please select at least one item from the playlist.")
        ydl_opts["playlist_items"] = ",".join(str(i) for i in unique_idx)
        on_log("INFO", "YT-DLP", f"Playlist selection active: {len(unique_idx)} item(s) ({ydl_opts['playlist_items']})")

    if ffmpeg_dir:
        ydl_opts["ffmpeg_location"] = ffmpeg_dir

    postprocessors: list[dict] = []
    supports_thumb = (
        cfg.embed_thumbnail
        and (
            (cfg.mode == "audio" and cfg.audio_format in ("mp3", "m4a", "flac", "opus"))
            or (cfg.mode == "video" and cfg.video_format in ("mp4", "mkv"))
        )
    )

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
            if cfg.audio_format == "mp3":
                ydl_opts["postprocessor_args"] = {"ffmpegmetadata": ["-id3v2_version", "3"]}
        if supports_thumb:
            ydl_opts["writethumbnail"] = True
            postprocessors.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg"})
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
        if supports_thumb:
            ydl_opts["writethumbnail"] = True
            postprocessors.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg"})
            postprocessors.append({"key": "EmbedThumbnail"})

    if postprocessors:
        ydl_opts["postprocessors"] = postprocessors

    on_progress(2.0, "Fetching YouTube stream info...", "", "")
    on_log(
        "INFO",
        "YT-DLP",
        f"Starting YouTube download ({cfg.mode}, "
        f"{cfg.video_format if cfg.mode == 'video' else cfg.audio_format}, "
        f"quality={cfg.video_quality if cfg.mode == 'video' else cfg.audio_quality})",
    )

    final_outputs: list[Path] = []

    def pp_hook(d: dict) -> None:
        if d.get("status") == "finished":
            info_d = d.get("info_dict") or {}
            fp = info_d.get("filepath")
            if fp:
                final_outputs.append(Path(fp))
                t = str(info_d.get("thumbnail") or "")
                if t:
                    thumb_map[str(Path(fp))] = t

    ydl_opts["postprocessor_hooks"] = [pp_hook]

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        _collect_paths_and_thumbs(info, final_outputs, thumb_map)

    candidates = final_outputs or downloaded_files
    resolved: list[Path] = []
    for p in candidates:
        if p.exists():
            resolved.append(p)
        elif cfg.mode == "video":
            for ext in (cfg.video_format, "mkv", "mp4", "webm"):
                alt = p.with_suffix(f".{ext}")
                if alt.exists():
                    resolved.append(alt)
                    if str(p) in thumb_map and str(alt) not in thumb_map:
                        thumb_map[str(alt)] = thumb_map[str(p)]
                    break
    unique_results = list(dict.fromkeys(resolved))

    if cfg.mode == "video":
        processed: list[Path] = []
        for path in unique_results:
            t_url = thumb_map.get(str(path), "")
            new_path = _transcode_video_if_needed(path, cfg, on_progress, on_log, cancel_event)
            if supports_thumb:
                _ensure_windows_thumbnail_embedded(new_path, None, t_url, on_log)
            else:
                _cleanup_sidecar_thumbnails(new_path)
            processed.append(new_path)
        unique_results = processed
    else:
        for path in unique_results:
            if supports_thumb:
                t_url = thumb_map.get(str(path), "")
                _ensure_windows_thumbnail_embedded(path, None, t_url, on_log)
            else:
                _cleanup_sidecar_thumbnails(path)

    on_progress(100.0, "Completed", "", "")
    return unique_results


def _score_spotify_candidate(track: SpotifyTrack, entry: dict) -> float | None:
    """Strictly score a YouTube search result against a SpotifyTrack."""
    raw_title = str(entry.get("title") or "")
    raw_channel = str(entry.get("uploader") or entry.get("channel") or "")
    cand_title = _norm(raw_title)
    cand_channel = _norm(raw_channel)

    if not cand_title:
        return None

    track_norm = _norm(track.title)
    core_track = _core_title(track.title)
    if not core_track:
        return None

    for kw in NOISE_KEYWORDS:
        if kw in cand_title and kw not in track_norm:
            return None

    title_words = [w for w in core_track.split() if len(w) > 1]
    title_match = core_track in cand_title or (
        bool(title_words) and all(w in cand_title for w in title_words)
    )
    if not title_match:
        return None

    artists = track.artists_list
    if not artists and track.artist:
        artists = [track.artist]

    is_topic = False
    channel_matches_artist = False
    title_has_artist = False

    for art in artists:
        art_norm = _norm(art)
        if not art_norm:
            continue
        if cand_channel in (f"{art_norm} topic", f"{art_norm} - topic") or (
            cand_channel.endswith(" topic") and art_norm in cand_channel
        ):
            is_topic = True
            channel_matches_artist = True
        elif art_norm in cand_channel or cand_channel in art_norm:
            channel_matches_artist = True
        if art_norm in cand_title:
            title_has_artist = True

    if artists and not (is_topic or channel_matches_artist or title_has_artist):
        return None

    cand_dur = float(entry.get("duration") or 0)
    track_dur = track.duration_ms / 1000.0 if track.duration_ms else 0.0
    dur_diff = abs(cand_dur - track_dur) if (cand_dur > 0 and track_dur > 0) else None
    if dur_diff is not None and dur_diff > 20.0:
        return None

    score = 0.0
    if is_topic:
        score += 120.0
    elif channel_matches_artist:
        score += 55.0
    if title_has_artist:
        score += 25.0
    if cand_title == core_track or cand_title == _norm(f"{track.primary_artist} {core_track}"):
        score += 35.0
    if dur_diff is not None:
        if dur_diff <= 4.0:
            score += 30.0
        elif dur_diff <= 10.0:
            score += 15.0
    if "official audio" in cand_title or "provided to youtube" in _norm(
        str(entry.get("description") or "")
    ):
        score += 15.0
    return score


def _find_strict_spotify_url(
    track: SpotifyTrack,
    cancel_event: threading.Event,
    on_log: LogCallback,
) -> str | None:
    """Search YouTube and return the best strictly-verified match URL, or None."""
    queries = []
    if track.primary_artist:
        queries.append(f"ytsearch10:{track.primary_artist} - {track.title} Topic")
        queries.append(f"ytsearch8:{track.primary_artist} - {track.title}")
    else:
        queries.append(f"ytsearch10:{track.title}")

    search_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }

    best_score = -1.0
    best_url: str | None = None
    best_label = ""

    with yt_dlp.YoutubeDL(search_opts) as ydl:
        for q in queries:
            if cancel_event.is_set():
                raise DownloadCancelled("Cancelled by user.")
            try:
                res = ydl.extract_info(q, download=False)
            except Exception:
                continue
            entries = (res or {}).get("entries") or []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                sc = _score_spotify_candidate(track, entry)
                if sc is not None and sc > best_score:
                    vid_url = entry.get("url") or entry.get("webpage_url")
                    if vid_url and not str(vid_url).startswith("http"):
                        vid_url = f"https://www.youtube.com/watch?v={vid_url}"
                    if vid_url:
                        best_score = sc
                        best_url = str(vid_url)
                        best_label = f"{entry.get('title', '')} ({entry.get('uploader', '')})"
            if best_score >= 120.0:
                break

    if best_url:
        on_log("DEBUG", "SPOTIFY", f"Matched '{track.display_name}' -> {best_label} [score={best_score:.0f}]")
    return best_url


def _download_spotify(
    url: str,
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
    selected_indices: list[int] | None = None,
    ai_api_key: str = "",
    prematched_urls: dict[int, str] | None = None,
) -> list[Path]:
    on_progress(2.0, "Resolving Spotify metadata...", "", "")
    col = resolve_spotify_url(url)

    numbered_tracks = list(enumerate(col.tracks, start=1))
    if selected_indices is not None:
        selected_set = set(selected_indices)
        numbered_tracks = [(idx, t) for idx, t in numbered_tracks if idx in selected_set]
        if not numbered_tracks:
            raise ValueError("Please select at least one track from the playlist.")

    total_tracks = len(numbered_tracks)
    style = getattr(cfg, "search_style", "strict" if cfg.strict_spotify_match else "simple")
    if style not in ("simple", "strict", "ai-assisted"):
        style = "strict" if cfg.strict_spotify_match else "simple"
    on_log("INFO", "SPOTIFY", f"Resolved {total_tracks}/{len(col.tracks)} track(s) ({style} mode): {col.title}")

    target_dir = (
        out_dir / _sanitize_filename(col.title)
        if col.kind in ("album", "playlist") and len(col.tracks) > 1
        else out_dir
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    quality = "0" if cfg.audio_quality == "Best" else cfg.audio_quality
    supports_thumb = cfg.embed_thumbnail and cfg.audio_format in ("mp3", "m4a", "flac", "opus")
    saved_files: list[Path] = []
    skipped = 0

    for pos, (orig_idx, track) in enumerate(numbered_tracks, start=1):
        if cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user.")

        base_pct = ((pos - 1) / total_tracks) * 100.0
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
                    f"[{pos}/{total_tracks}] {track.display_name}",
                    _format_bytes_speed(d.get("speed")),
                    _format_eta(d.get("eta")),
                )

        used_default_search = False
        pre_url = (prematched_urls or {}).get(orig_idx)
        if pre_url:
            target_url = pre_url
            on_log("INFO", "SPOTIFY", f"Using verified match for '{track.display_name}' -> {pre_url}")
        elif style == "ai-assisted" and (ai_api_key or "").strip():
            on_progress(
                base_pct,
                f"[{pos}/{total_tracks}] AI comparing platforms: {track.display_name}",
                "",
                "",
            )
            try:
                from core.ai_matcher import compare_platforms_with_ai, fetch_youtube_candidates

                cands = fetch_youtube_candidates(track.search_query, limit=6)
                if cands:
                    res = compare_platforms_with_ai(
                        provider=cfg.ai_provider,
                        api_key=ai_api_key,
                        source_track={
                            "title": track.title,
                            "artist": track.artist,
                            "album": track.album,
                            "duration_sec": int(track.duration_ms / 1000) if track.duration_ms else 0,
                        },
                        candidates=cands,
                        source_platform="Spotify",
                    )
                    if 0 <= res.recommended_index < len(cands):
                        target_url = cands[res.recommended_index]["url"]
                        on_log(
                            "INFO",
                            "AI-MATCH",
                            f"[{cfg.ai_provider}] {res.verdict} ({res.confidence}%): {res.summary}",
                        )
                    else:
                        target_url = None
                else:
                    target_url = None
            except Exception as exc:
                on_log("WARN", "AI-MATCH", f"AI comparison failed ({exc}); falling back to strict match.")
                target_url = _find_strict_spotify_url(track, cancel_event, on_log)
            if not target_url:
                skipped += 1
                on_log("WARN", "SPOTIFY", f"Skipped (no verified match): {track.display_name}")
                continue
        elif style in ("strict", "ai-assisted"):
            on_progress(
                base_pct,
                f"[{pos}/{total_tracks}] Verifying match: {track.display_name}",
                "",
                "",
            )
            target_url = _find_strict_spotify_url(track, cancel_event, on_log)
            if not target_url:
                skipped += 1
                on_log("WARN", "SPOTIFY", f"Skipped (no exact artist/title match): {track.display_name}")
                continue
        else:
            target_url = track.search_query
            used_default_search = True

        postprocessors: list[dict] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": cfg.audio_format,
                "preferredquality": quality,
            }
        ]
        if cfg.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata"})
        if supports_thumb:
            postprocessors.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg"})
            postprocessors.append({"key": "EmbedThumbnail"})

        ydl_opts: dict = {
            "format": "bestaudio/best",
            "outtmpl": str(target_dir / f"{safe_name}.%(ext)s"),
            "progress_hooks": [hook],
            "logger": _YdlLogger(on_log),
            "postprocessors": postprocessors,
            "writethumbnail": supports_thumb,
            "quiet": True,
            "no_warnings": False,
            "windowsfilenames": True,
        }
        if cfg.embed_metadata and cfg.audio_format == "mp3":
            ydl_opts["postprocessor_args"] = {"ffmpegmetadata": ["-id3v2_version", "3"]}
        if used_default_search:
            ydl_opts["default_search"] = "ytsearch1"
        if ffmpeg_dir:
            ydl_opts["ffmpeg_location"] = ffmpeg_dir

        on_progress(base_pct, f"[{pos}/{total_tracks}] Downloading: {track.display_name}", "", "")
        on_log("INFO", "SPOTIFY", f"Downloading [{pos}/{total_tracks}]: {track.display_name}")

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([target_url])

        expected = target_dir / f"{safe_name}.{cfg.audio_format}"
        if expected.exists():
            if supports_thumb:
                _ensure_windows_thumbnail_embedded(
                    expected,
                    None,
                    track.cover_url or col.cover_url,
                    on_log,
                )
            else:
                _cleanup_sidecar_thumbnails(expected)
            saved_files.append(expected)

    summary = f"Completed {len(saved_files)}/{total_tracks} track(s)"
    if skipped:
        summary += f" ({skipped} skipped)"
    on_progress(100.0, summary, "", "")
    return saved_files
