from __future__ import annotations

import collections
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import re
import subprocess
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import yt_dlp

from core.config import AppConfig, find_binary
from core.spotify_resolver import SpotifyTrack, is_spotify_url, resolve_spotify_url

ProgressCallback = Callable[[float, str, str, str], None]
LogCallback = Callable[[str], None]

_MAX_CONCURRENT_ITEMS = 4
_SEARCH_YDL_LOCAL = threading.local()


def _fast_ydl_base_opts() -> dict:
    return {
        "concurrent_fragment_downloads": 8,
        "http_chunk_size": 10 * 1024 * 1024,
        "buffersize": 64 * 1024,
        "retries": 5,
        "fragment_retries": 5,
        "file_access_retries": 3,
        "socket_timeout": 20,
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
    }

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
class PlaylistItem:
    index: int
    title: str
    artist: str = ""
    url: str = ""
    duration_sec: int = 0
    spotify_track: SpotifyTrack | None = None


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
    playlist_items: list[PlaylistItem] | None = None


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


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _core_title(title: str) -> str:
    # Strip trailing/inline featuring or remaster tags for strict core comparison
    stripped = re.sub(
        r"\s*[\(\[]\s*(?:feat\.?|ft\.?|with|remaster(?:ed)?|official.*|audio|lyric.*|video)\b[^\)\]]*[\)\]]",
        "",
        title or "",
        flags=re.IGNORECASE,
    )
    return _norm(stripped) or _norm(title)


def is_youtube_playlist_url(url: str) -> bool:
    """Auto-detect whether a YouTube URL targets a playlist vs a single video/song."""
    try:
        parsed = urlparse(url.strip())
        path = (parsed.path or "").lower().rstrip("/")
        qs = parse_qs(parsed.query)
    except Exception:
        return False

    if path == "/playlist" or path.endswith("/playlist"):
        return True

    list_vals = qs.get("list") or []
    host = (parsed.netloc or "").lower()
    has_video_id = bool(qs.get("v")) or "youtu.be" in host or any(
        seg in path for seg in ("/shorts/", "/live/", "/embed/")
    )
    return bool(list_vals and not has_video_id)


def inspect_url(url: str) -> MediaPreview:
    """Fetch metadata preview for a YouTube or Spotify URL."""
    clean_url = url.strip()
    if not clean_url:
        raise ValueError("Please enter a valid YouTube or Spotify URL.")

    if is_spotify_url(clean_url):
        col = resolve_spotify_url(clean_url)
        is_pl = col.kind in ("album", "playlist")
        pl_items: list[PlaylistItem] | None = None
        if is_pl or len(col.tracks) > 1:
            pl_items = [
                PlaylistItem(
                    index=i,
                    title=t.title,
                    artist=t.artist,
                    url=t.track_url,
                    duration_sec=int(round((t.duration_ms or 0) / 1000.0)),
                    spotify_track=t,
                )
                for i, t in enumerate(col.tracks, start=1)
            ]
        return MediaPreview(
            source="spotify",
            title=col.title,
            subtitle=col.subtitle,
            thumbnail_url=col.cover_url,
            is_playlist=is_pl,
            item_count=len(col.tracks),
            spotify_tracks=col.tracks,
            playlist_items=pl_items,
        )

    is_yt_playlist = is_youtube_playlist_url(clean_url)
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "noplaylist": not is_yt_playlist,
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
    pl_items_yt: list[PlaylistItem] | None = None
    if is_pl:
        subtitle = f"Playlist · {len(entries)} items · {uploader}"
        pl_items_yt = []
        for idx, entry in enumerate(entries, start=1):
            if not isinstance(entry, dict):
                continue
            raw_u = entry.get("url") or entry.get("webpage_url") or entry.get("id") or ""
            item_url = str(raw_u).strip()
            if item_url and not item_url.startswith("http"):
                item_url = f"https://www.youtube.com/watch?v={item_url}"
            if not item_url:
                continue
            e_title = str(entry.get("title") or f"Video {idx}")
            e_artist = str(entry.get("uploader") or entry.get("channel") or "")
            e_dur = int(entry.get("duration") or 0)
            pl_items_yt.append(
                PlaylistItem(
                    index=idx,
                    title=e_title,
                    artist=e_artist,
                    url=item_url,
                    duration_sec=e_dur,
                )
            )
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
        playlist_items=pl_items_yt,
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
        on_log("FFmpeg not found; skipping custom codec/compression pass.")
        return filepath

    target_ext = f".{cfg.video_format}"
    temp_out = filepath.with_name(f"{filepath.stem}.sv_tmp{target_ext}")
    duration_sec = _probe_duration_seconds(filepath)

    # Ensure even pixel dimensions & 8-bit 4:2:0 compatibility (fixes 4K/8K Best VP9/AV1 sources)
    vf_even = "scale=trunc(iw/2)*2:trunc(ih/2)*2"

    if cfg.video_format == "webm":
        # WebM only supports VP8/VP9/AV1 — never pass libx264/libx265 or -preset
        vcodec = "libvpx-vp9"
        acodec = "libopus"
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(filepath),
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
            "-threads",
            "0",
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
            "-threads",
            "0",
        ]
        if vcodec == "libx265":
            cmd += ["-tag:v", "hvc1"]
        cmd += ["-c:a", acodec, "-b:a", "192k"]
        if cfg.video_format == "mp4":
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(temp_out))

    on_progress(91.0, f"Optimizing ({vcodec}, CRF {cfg.compression_crf})...", "", "")
    on_log(f"Running FFmpeg optimization: {vcodec} CRF={cfg.compression_crf}")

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

    # Continuously drain stderr on a reader thread to prevent OS pipe buffer deadlocks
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
        raise RuntimeError(f"FFmpeg compression failed (exit {proc.returncode}): {err[-350:]}")

    final_path = filepath.with_suffix(target_ext)
    if filepath.exists() and filepath != temp_out:
        filepath.unlink(missing_ok=True)
    if final_path.exists() and final_path != temp_out:
        final_path.unlink(missing_ok=True)
    temp_out.rename(final_path)
    return final_path


def download_media(
    url: str,
    cfg: AppConfig,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
    selected_urls: list[str] | None = None,
    selected_spotify_tracks: list[SpotifyTrack] | None = None,
) -> list[Path]:
    """Download a YouTube or Spotify URL according to AppConfig."""
    out_dir = Path(cfg.download_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_dir = _ffmpeg_location_arg()
    if not ffmpeg_dir:
        on_log("Warning: FFmpeg was not detected. Some conversions may be unavailable.")

    if is_spotify_url(url):
        return _download_spotify(
            url,
            out_dir,
            cfg,
            ffmpeg_dir,
            on_progress,
            on_log,
            cancel_event,
            selected_tracks=selected_spotify_tracks,
        )
    return _download_youtube(
        url,
        out_dir,
        cfg,
        ffmpeg_dir,
        on_progress,
        on_log,
        cancel_event,
        selected_urls=selected_urls,
    )


def _collect_paths_from_info(info: dict | None, out: list[Path]) -> None:
    if not isinstance(info, dict):
        return
    if "entries" in info and info["entries"]:
        for entry in info["entries"]:
            _collect_paths_from_info(entry, out)
        return
    for req in info.get("requested_downloads") or []:
        fp = req.get("filepath")
        if fp:
            out.append(Path(fp))
    fp = info.get("filepath") or info.get("_filename")
    if fp:
        out.append(Path(fp))


def _expand_youtube_playlist_urls(url: str) -> list[str]:
    """Quickly resolve a YouTube playlist URL into individual video URLs for parallel download."""
    flat_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "noplaylist": False,
        "skip_download": True,
        "socket_timeout": 15,
    }
    try:
        with yt_dlp.YoutubeDL(flat_opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not isinstance(info, dict):
            return []
        entries = list(info.get("entries") or [])
        urls: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            raw_u = entry.get("url") or entry.get("webpage_url") or entry.get("id") or ""
            item_url = str(raw_u).strip()
            if item_url and not item_url.startswith("http"):
                item_url = f"https://www.youtube.com/watch?v={item_url}"
            if item_url:
                urls.append(item_url)
        return urls
    except Exception:
        return []


def _build_youtube_ydl_opts(
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    noplaylist: bool,
) -> dict:
    ydl_opts = _fast_ydl_base_opts()
    ydl_opts["outtmpl"] = str(out_dir / "%(title)s.%(ext)s")
    ydl_opts["noplaylist"] = noplaylist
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
    return ydl_opts


def _download_youtube(
    url: str,
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
    selected_urls: list[str] | None = None,
) -> list[Path]:
    if selected_urls is not None and len(selected_urls) == 0:
        raise ValueError("No items were selected for download.")

    on_progress(2.0, "Fetching YouTube stream info...", "", "")

    is_yt_playlist = False if selected_urls is not None else is_youtube_playlist_url(url)
    if selected_urls is not None:
        targets = list(selected_urls)
        noplaylist_flag = True
        kind_label = f"selected playlist items ({len(targets)})"
    elif is_yt_playlist:
        expanded = _expand_youtube_playlist_urls(url)
        if len(expanded) > 1:
            targets = expanded
            noplaylist_flag = True
            kind_label = f"playlist ({len(targets)} items)"
        else:
            targets = [url]
            noplaylist_flag = False
            kind_label = "playlist"
    else:
        targets = [url]
        noplaylist_flag = True
        kind_label = "single media"

    on_log(
        f"Detected YouTube {kind_label}; starting download ({cfg.mode}, "
        f"{cfg.video_format if cfg.mode == 'video' else cfg.audio_format})"
    )

    total = len(targets)
    needs_transcode = cfg.mode == "video" and (
        cfg.codec in ("h264", "h265") or cfg.compression_crf != 23
    )
    dl_span = 90.0 if needs_transcode else 99.0

    prog_lock = threading.Lock()
    item_fracs = [0.0] * total
    item_speeds: dict[int, float] = {}
    item_etas: dict[int, float] = {}
    done_count = 0
    per_item_outputs: list[list[Path]] = [[] for _ in range(total)]

    def _run_one(item_idx: int, target_u: str) -> None:
        nonlocal done_count
        if cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user.")

        local_downloaded: list[Path] = []
        local_final: list[Path] = []
        prefix = f"[{item_idx + 1}/{total}] " if total > 1 else ""

        def hook(d: dict) -> None:
            if cancel_event.is_set():
                raise DownloadCancelled("Cancelled by user.")
            status = d.get("status")
            if status == "downloading":
                total_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done_b = d.get("downloaded_bytes") or 0
                frac = (done_b / total_b) if total_b > 0 else 0.0
                spd = float(d.get("speed") or 0.0)
                eta = d.get("eta")
                filename = Path(d.get("filename") or "").name
                with prog_lock:
                    item_fracs[item_idx] = min(0.98, max(item_fracs[item_idx], frac * 0.98))
                    if spd > 0:
                        item_speeds[item_idx] = spd
                    else:
                        item_speeds.pop(item_idx, None)
                    if eta is not None:
                        item_etas[item_idx] = float(eta)
                    else:
                        item_etas.pop(item_idx, None)
                    pct = 2.0 + (sum(item_fracs) / total) * (dl_span - 2.0)
                    agg_speed = _format_bytes_speed(sum(item_speeds.values()) or None)
                    max_eta = max(item_etas.values()) if item_etas else None
                    eta_str = _format_eta(max_eta)
                    label = (
                        f"[{done_count}/{total}] Downloading {filename}"
                        if total > 1
                        else f"{prefix}Downloading {filename}"
                    )
                on_progress(pct, label, agg_speed, eta_str)
            elif status == "finished":
                fname = d.get("filename")
                if fname:
                    local_downloaded.append(Path(fname))
                with prog_lock:
                    item_fracs[item_idx] = max(item_fracs[item_idx], 0.98)
                    item_speeds.pop(item_idx, None)
                    item_etas.pop(item_idx, None)
                    pct = 2.0 + (sum(item_fracs) / total) * (dl_span - 2.0)
                    label = (
                        f"[{done_count}/{total}] Processing media..."
                        if total > 1
                        else f"{prefix}Processing media..."
                    )
                on_progress(pct, label, "", "")

        def pp_hook(d: dict) -> None:
            if d.get("status") == "finished":
                fp = d.get("info_dict", {}).get("filepath")
                if fp:
                    local_final.append(Path(fp))

        ydl_opts = _build_youtube_ydl_opts(out_dir, cfg, ffmpeg_dir, noplaylist=noplaylist_flag)
        ydl_opts["progress_hooks"] = [hook]
        ydl_opts["postprocessor_hooks"] = [pp_hook]

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_u, download=True)
            _collect_paths_from_info(info, local_final)

        with prog_lock:
            done_count += 1
            item_fracs[item_idx] = 1.0
            item_speeds.pop(item_idx, None)
            item_etas.pop(item_idx, None)
            pct = 2.0 + (sum(item_fracs) / total) * (dl_span - 2.0)
        if total > 1:
            on_progress(pct, f"[{done_count}/{total}] Completed item", "", "")

        per_item_outputs[item_idx] = local_final or local_downloaded

    if total == 1:
        _run_one(0, targets[0])
    else:
        workers = min(_MAX_CONCURRENT_ITEMS, total)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_run_one, idx, u) for idx, u in enumerate(targets)]
            for fut in as_completed(futures):
                fut.result()

    candidates: list[Path] = []
    for sub in per_item_outputs:
        candidates.extend(sub)

    # Also resolve merged extension variants if Merger kept a different container
    resolved: list[Path] = []
    for p in candidates:
        if p.exists():
            resolved.append(p)
        elif cfg.mode == "video":
            for ext in (cfg.video_format, "mkv", "mp4", "webm"):
                alt = p.with_suffix(f".{ext}")
                if alt.exists():
                    resolved.append(alt)
                    break
    unique_results = list(dict.fromkeys(resolved))

    if cfg.mode == "video":
        processed: list[Path] = []
        for path in unique_results:
            processed.append(_transcode_video_if_needed(path, cfg, on_progress, on_log, cancel_event))
        unique_results = processed

    on_progress(100.0, "Completed", "", "")
    return unique_results


def _score_spotify_candidate(track: SpotifyTrack, entry: dict) -> float | None:
    """Strictly score a YouTube search result against a SpotifyTrack.

    Allows '<Artist> - Topic' uploads as well as exact '<Artist> - <Title>' matches.
    Returns None if the candidate does not pass strict verification.
    """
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

    # Reject covers/remixes/live/etc. unless the Spotify track itself has that keyword
    for kw in NOISE_KEYWORDS:
        if kw in cand_title and kw not in track_norm:
            return None

    # Title match check: exact substring or all significant title words present
    title_words = [w for w in core_track.split() if len(w) > 1]
    title_match = core_track in cand_title or (
        bool(title_words) and all(w in cand_title for w in title_words)
    )
    if not title_match:
        return None

    # Artist & "<Artist> - Topic" check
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

    # Duration sanity check (if Spotify gave track duration and YouTube returned duration)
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


def _get_thread_search_ydl() -> yt_dlp.YoutubeDL:
    ydl = getattr(_SEARCH_YDL_LOCAL, "ydl", None)
    if ydl is None:
        search_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "socket_timeout": 15,
        }
        ydl = yt_dlp.YoutubeDL(search_opts)
        _SEARCH_YDL_LOCAL.ydl = ydl
    return ydl


def _find_strict_spotify_url(track: SpotifyTrack, cancel_event: threading.Event) -> str | None:
    """Search YouTube and return the best strictly-verified match URL, or None."""
    queries = []
    if track.primary_artist:
        queries.append(f"ytsearch6:{track.primary_artist} - {track.title} Topic")
        queries.append(f"ytsearch6:{track.primary_artist} - {track.title}")
    else:
        queries.append(f"ytsearch8:{track.title}")

    best_score = -1.0
    best_url: str | None = None
    ydl = _get_thread_search_ydl()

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
        # If we already found a strong Topic match, no need to run fallback query
        if best_score >= 120.0:
            break

    return best_url


def _download_spotify(
    url: str,
    out_dir: Path,
    cfg: AppConfig,
    ffmpeg_dir: str | None,
    on_progress: ProgressCallback,
    on_log: LogCallback,
    cancel_event: threading.Event,
    selected_tracks: list[SpotifyTrack] | None = None,
) -> list[Path]:
    on_progress(2.0, "Resolving Spotify metadata...", "", "")
    col = resolve_spotify_url(url)
    if selected_tracks is not None:
        if len(selected_tracks) == 0:
            raise ValueError("No tracks were selected for download.")
        tracks = selected_tracks
    else:
        tracks = col.tracks
    total_tracks = len(tracks)
    mode_desc = "strict" if cfg.strict_spotify_match else "loose"
    kind_desc = f"Spotify {col.kind}" if col.kind in ("album", "playlist") else "single Spotify track"
    sel_note = (
        f"{total_tracks}/{len(col.tracks)} selected track(s)"
        if selected_tracks is not None and len(col.tracks) > 1
        else f"{total_tracks} track(s)"
    )
    on_log(f"Detected {kind_desc} ({sel_note}, {mode_desc} matching): {col.title}")

    target_dir = (
        out_dir / _sanitize_filename(col.title)
        if col.kind in ("album", "playlist") and (total_tracks > 1 or len(col.tracks) > 1)
        else out_dir
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    # Deduplicate filenames so parallel track workers never collide on temp or output files
    seen_names: dict[str, int] = {}
    unique_names: list[str] = []
    for track in tracks:
        base = _sanitize_filename(track.display_name)
        count = seen_names.get(base, 0) + 1
        seen_names[base] = count
        unique_names.append(base if count == 1 else f"{base} ({count})")

    quality = "0" if cfg.audio_quality == "Best" else cfg.audio_quality
    prog_lock = threading.Lock()
    track_fracs = [0.0] * total_tracks
    track_speeds: dict[int, float] = {}
    track_etas: dict[int, float] = {}
    completed_count = 0
    skipped_count = 0
    ordered_results: list[Path | None] = [None] * total_tracks

    def _emit_spotify_progress(status_text: str, include_speed: bool = True) -> None:
        with prog_lock:
            pct = 2.0 + (sum(track_fracs) / total_tracks) * 97.0
            agg_speed = (
                _format_bytes_speed(sum(track_speeds.values()) or None)
                if include_speed
                else ""
            )
            max_eta = max(track_etas.values()) if (include_speed and track_etas) else None
            eta_str = _format_eta(max_eta)
        on_progress(pct, status_text, agg_speed, eta_str)

    def _process_track(idx_zero: int, track: SpotifyTrack, safe_name: str) -> None:
        nonlocal completed_count, skipped_count
        if cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user.")

        idx = idx_zero + 1
        if cfg.strict_spotify_match:
            _emit_spotify_progress(
                f"[{idx}/{total_tracks}] Verifying match: {track.display_name}",
                include_speed=False,
            )
            target_url = _find_strict_spotify_url(track, cancel_event)
            if not target_url:
                with prog_lock:
                    skipped_count += 1
                    completed_count += 1
                    track_fracs[idx_zero] = 1.0
                on_log(f"Skipped (no exact artist/title match): {track.display_name}")
                _emit_spotify_progress(
                    f"[{completed_count}/{total_tracks}] Skipped: {track.display_name}",
                    include_speed=False,
                )
                return
            with prog_lock:
                track_fracs[idx_zero] = max(track_fracs[idx_zero], 0.12)
        else:
            target_url = track.search_query

        def hook(d: dict) -> None:
            if cancel_event.is_set():
                raise DownloadCancelled("Cancelled by user.")
            status = d.get("status")
            if status == "downloading":
                total_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done_b = d.get("downloaded_bytes") or 0
                frac = (done_b / total_b) if total_b > 0 else 0.0
                spd = float(d.get("speed") or 0.0)
                eta = d.get("eta")
                with prog_lock:
                    track_fracs[idx_zero] = max(track_fracs[idx_zero], 0.12 + frac * 0.78)
                    if spd > 0:
                        track_speeds[idx_zero] = spd
                    else:
                        track_speeds.pop(idx_zero, None)
                    if eta is not None:
                        track_etas[idx_zero] = float(eta)
                    else:
                        track_etas.pop(idx_zero, None)
                _emit_spotify_progress(f"[{idx}/{total_tracks}] {track.display_name}")
            elif status == "finished":
                with prog_lock:
                    track_fracs[idx_zero] = max(track_fracs[idx_zero], 0.90)
                    track_speeds.pop(idx_zero, None)
                    track_etas.pop(idx_zero, None)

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

        ydl_opts = _fast_ydl_base_opts()
        ydl_opts.update(
            {
                "format": "bestaudio/best",
                "outtmpl": str(target_dir / f"{safe_name}.%(ext)s"),
                "progress_hooks": [hook],
                "postprocessors": postprocessors,
                "writethumbnail": cfg.embed_thumbnail,
            }
        )
        if not cfg.strict_spotify_match:
            ydl_opts["default_search"] = "ytsearch1"
        if ffmpeg_dir:
            ydl_opts["ffmpeg_location"] = ffmpeg_dir

        _emit_spotify_progress(
            f"[{idx}/{total_tracks}] Downloading: {track.display_name}",
            include_speed=False,
        )
        on_log(f"Downloading Spotify track {idx}/{total_tracks}: {track.display_name}")

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([target_url])

        expected = target_dir / f"{safe_name}.{cfg.audio_format}"
        with prog_lock:
            completed_count += 1
            track_fracs[idx_zero] = 1.0
            track_speeds.pop(idx_zero, None)
            track_etas.pop(idx_zero, None)
            if expected.exists():
                ordered_results[idx_zero] = expected
        _emit_spotify_progress(
            f"[{completed_count}/{total_tracks}] Saved: {track.display_name}",
            include_speed=False,
        )

    if total_tracks == 1:
        _process_track(0, tracks[0], unique_names[0])
    else:
        workers = min(_MAX_CONCURRENT_ITEMS, total_tracks)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_process_track, i, trk, uname)
                for i, (trk, uname) in enumerate(zip(tracks, unique_names))
            ]
            for fut in as_completed(futures):
                fut.result()

    saved_files = [p for p in ordered_results if p is not None]
    summary = f"Completed {len(saved_files)}/{total_tracks} track(s)"
    if skipped_count:
        summary += f" ({skipped_count} skipped)"
    on_progress(100.0, summary, "", "")
    return saved_files
