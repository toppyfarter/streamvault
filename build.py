import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parent
BIN_DIR = ROOT / "bin"
EXE_EXT = ".exe" if os.name == "nt" else ""
_MIN_BIN_BYTES = 100 * 1024

FFMPEG_MIRRORS_WIN = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
]
FFMPEG_MIRRORS_LINUX = [
    "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz",
    "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
]


def _ffmpeg_cache_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "StreamVault" / "cache" / "bin"


def _is_valid_binary(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size >= _MIN_BIN_BYTES
    except OSError:
        return False


def _pip_cache_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "StreamVault" / "cache" / "pip"


def ensure_dependencies(silent: bool = False) -> None:
    """Ensure build and runtime Python dependencies are installed using Python/pip."""
    import importlib.util

    required = [
        ("PySide6", "PySide6>=6.7.0"),
        ("yt_dlp", "yt-dlp>=2024.8.0"),
        ("requests", "requests>=2.31.0"),
        ("mutagen", "mutagen>=1.47.0"),
        ("PIL", "pillow>=10.0.0"),
        ("PyInstaller", "pyinstaller"),
    ]
    missing = [pkg for mod, pkg in required if importlib.util.find_spec(mod) is None]
    if not missing:
        return

    if not silent:
        print(f"Installing missing Python dependencies ({', '.join(missing)})...")

    cache_dir = _pip_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--prefer-binary",
        "--disable-pip-version-check",
        "--no-input",
        "--cache-dir",
        str(cache_dir),
    ]
    if silent:
        cmd.append("--quiet")

    # Install only missing packages; fall back to requirements.txt if all runtime deps are missing
    req_file = ROOT / "requirements.txt"
    if len(missing) == len(required) and req_file.is_file():
        cmd.extend(["-r", str(req_file), "pyinstaller"])
    else:
        cmd.extend(missing)

    run_kw: dict = {"check": True}
    if os.name == "nt":
        run_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if silent:
        run_kw["stdout"] = subprocess.DEVNULL
        run_kw["stderr"] = subprocess.PIPE
    subprocess.run(cmd, **run_kw)


def _build_http_session():
    import requests
    from requests.adapters import HTTPAdapter

    session = requests.Session()
    session.headers.update({"User-Agent": "StreamVault-Builder/1.0"})
    adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _probe_download(session, url: str) -> tuple[str, int, bool]:
    """Return (resolved_url, content_length, supports_ranges)."""
    try:
        r = session.head(url, allow_redirects=True, timeout=(10, 20))
        if r.ok:
            length = int(r.headers.get("Content-Length") or 0)
            accept_ranges = "bytes" in (r.headers.get("Accept-Ranges") or "").lower()
            if length > 0:
                return r.url, length, accept_ranges
    except Exception:
        pass

    # Some CDNs block HEAD or omit Content-Length; probe with a 1-byte Range GET
    with session.get(
        url,
        headers={"Range": "bytes=0-0"},
        stream=True,
        allow_redirects=True,
        timeout=(10, 20),
    ) as r:
        r.raise_for_status()
        resolved = r.url
        content_range = r.headers.get("Content-Range") or ""
        if "/" in content_range:
            total_str = content_range.rsplit("/", 1)[-1].strip()
            if total_str.isdigit():
                return resolved, int(total_str), r.status_code == 206
        length = int(r.headers.get("Content-Length") or 0)
        accept_ranges = r.status_code == 206 or "bytes" in (
            r.headers.get("Accept-Ranges") or ""
        ).lower()
        return resolved, length, accept_ranges


def _download_range_chunk(
    session,
    url: str,
    dest_path: Path,
    start: int,
    end: int,
) -> None:
    headers = {"Range": f"bytes={start}-{end}"}
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            with session.get(url, headers=headers, stream=True, timeout=(10, 45)) as r:
                if r.status_code not in (200, 206):
                    r.raise_for_status()
                offset = start
                with open(dest_path, "r+b") as f:
                    f.seek(offset)
                    for chunk in r.iter_content(chunk_size=512 * 1024):
                        if not chunk:
                            continue
                        remaining = (end - offset) + 1
                        if remaining <= 0:
                            break
                        if len(chunk) > remaining:
                            chunk = chunk[:remaining]
                        f.write(chunk)
                        offset += len(chunk)
            if offset < end + 1:
                raise IOError(f"Short range read: got {offset - start} of {end - start + 1} bytes")
            return
        except Exception as exc:
            last_exc = exc
            time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"Chunk download failed ({start}-{end}): {last_exc}")


def _fast_download(url: str, dest_path: Path, silent: bool = False) -> None:
    """Download a file using multi-connection HTTP Range requests when supported."""
    session = _build_http_session()
    try:
        resolved_url, total_size, supports_ranges = _probe_download(session, url)

        if supports_ranges and total_size >= 4 * 1024 * 1024:
            workers = 8
            if not silent:
                mb = total_size / (1024 * 1024)
                print(f"Downloading ({mb:.1f} MB, {workers} parallel streams)...")
            with open(dest_path, "wb") as f:
                f.truncate(total_size)

            part_size = total_size // workers
            ranges: list[tuple[int, int]] = []
            for i in range(workers):
                s = i * part_size
                e = (total_size - 1) if i == workers - 1 else ((i + 1) * part_size - 1)
                ranges.append((s, e))

            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(_download_range_chunk, session, resolved_url, dest_path, s, e)
                    for s, e in ranges
                ]
                for fut in as_completed(futures):
                    fut.result()

            actual_size = dest_path.stat().st_size
            if actual_size != total_size:
                raise IOError(f"Downloaded size mismatch ({actual_size} != {total_size})")
            return

        # Fallback: single-stream with large 1 MB chunks + retries
        if not silent:
            if total_size > 0:
                print(f"Downloading ({total_size / (1024 * 1024):.1f} MB)...")
            else:
                print("Downloading FFmpeg archive...")
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                with session.get(resolved_url, stream=True, timeout=(10, 60)) as r:
                    r.raise_for_status()
                    expected = int(r.headers.get("Content-Length") or total_size or 0)
                    written = 0
                    with open(dest_path, "wb") as f:
                        for chunk in r.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                f.write(chunk)
                                written += len(chunk)
                    if expected and written < expected:
                        raise IOError(f"Incomplete download ({written} < {expected})")
                return
            except Exception as exc:
                last_exc = exc
                dest_path.unlink(missing_ok=True)
                time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"Stream download failed: {last_exc}")
    finally:
        session.close()


def _atomic_write_stream(src_stream, dst_path: Path) -> None:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_name(f".{dst_path.name}.tmp")
    try:
        with open(tmp_path, "wb") as dst_f:
            shutil.copyfileobj(src_stream, dst_f, length=1024 * 1024)
        os.replace(tmp_path, dst_path)
        if os.name != "nt":
            os.chmod(dst_path, 0o755)
    finally:
        tmp_path.unlink(missing_ok=True)


def _extract_ffmpeg_archive(archive_path: Path, targets: dict[str, Path]) -> None:
    """Safely extract ffmpeg and ffprobe binaries from .zip or .tar.* archive."""
    wanted = {k.lower(): v for k, v in targets.items()}
    extracted: set[str] = set()

    if zipfile.is_zipfile(archive_path):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                base = Path(info.filename).name.lower()
                if base in wanted and base not in extracted:
                    with zf.open(info, "r") as src_f:
                        _atomic_write_stream(src_f, wanted[base])
                    extracted.add(base)
                    if len(extracted) == len(wanted):
                        break
    elif tarfile.is_tarfile(archive_path):
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                base = Path(member.name).name.lower()
                if base in wanted and base not in extracted:
                    src_f = tf.extractfile(member)
                    if src_f is None:
                        continue
                    with src_f:
                        _atomic_write_stream(src_f, wanted[base])
                    extracted.add(base)
                    if len(extracted) == len(wanted):
                        break
    else:
        raise ValueError(f"Downloaded file is not a valid archive: {archive_path.name}")

    missing = [name for name, path in wanted.items() if not _is_valid_binary(path)]
    if missing:
        raise RuntimeError(f"Archive did not contain valid binaries: {', '.join(missing)}")


def _copy_if_valid(src: Path, dst: Path) -> bool:
    if not _is_valid_binary(src):
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        if os.name != "nt":
            os.chmod(dst, 0o755)
        return _is_valid_binary(dst)
    finally:
        tmp.unlink(missing_ok=True)


def ensure_ffmpeg(silent: bool = False) -> None:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    ffmpeg_name = f"ffmpeg{EXE_EXT}"
    ffprobe_name = f"ffprobe{EXE_EXT}"
    ffmpeg_exe = BIN_DIR / ffmpeg_name
    ffprobe_exe = BIN_DIR / ffprobe_name

    if _is_valid_binary(ffmpeg_exe) and _is_valid_binary(ffprobe_exe):
        return

    cache_dir = _ffmpeg_cache_dir()
    cached_ffmpeg = cache_dir / ffmpeg_name
    cached_ffprobe = cache_dir / ffprobe_name

    # 1. Reuse persistent local cache from previous builds (instant)
    if _is_valid_binary(cached_ffmpeg) and _is_valid_binary(cached_ffprobe):
        _copy_if_valid(cached_ffmpeg, ffmpeg_exe)
        _copy_if_valid(cached_ffprobe, ffprobe_exe)
        if _is_valid_binary(ffmpeg_exe) and _is_valid_binary(ffprobe_exe):
            if not silent:
                print("Using cached FFmpeg binaries.")
            return

    # 2. Reuse binaries already installed on system PATH if valid
    for tool_name, dst, cache_dst in (
        ("ffmpeg", ffmpeg_exe, cached_ffmpeg),
        ("ffprobe", ffprobe_exe, cached_ffprobe),
    ):
        if _is_valid_binary(dst):
            continue
        found = shutil.which(tool_name)
        if found:
            found_p = Path(found)
            if os.name == "nt" and found_p.suffix.lower() != ".exe":
                continue
            if _copy_if_valid(found_p, dst):
                _copy_if_valid(dst, cache_dst)

    if _is_valid_binary(ffmpeg_exe) and _is_valid_binary(ffprobe_exe):
        return

    # 3. Download from fastest available mirror using parallel HTTP Range requests
    if os.name == "nt":
        mirrors = FFMPEG_MIRRORS_WIN
    elif sys.platform.startswith("linux"):
        mirrors = FFMPEG_MIRRORS_LINUX
    else:
        raise RuntimeError(
            "FFmpeg and ffprobe were not found on PATH. Please install FFmpeg (e.g. `brew install ffmpeg`) before building."
        )

    if not silent:
        print(f"Downloading FFmpeg binaries to bundle into StreamVault{EXE_EXT}...")

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="sv_ffmpeg_") as tmpdir:
        for idx, url in enumerate(mirrors, start=1):
            suffix = ".tar.xz" if url.endswith(".tar.xz") else ".zip"
            archive_path = Path(tmpdir) / f"ffmpeg_{idx}{suffix}"
            try:
                _fast_download(url, archive_path, silent=silent)
                _extract_ffmpeg_archive(
                    archive_path,
                    {ffmpeg_name: ffmpeg_exe, ffprobe_name: ffprobe_exe},
                )
                # Populate persistent cache for future builds / self-updates
                _copy_if_valid(ffmpeg_exe, cached_ffmpeg)
                _copy_if_valid(ffprobe_exe, cached_ffprobe)
                return
            except Exception as exc:
                errors.append(f"{url}: {exc}")
                archive_path.unlink(missing_ok=True)
                if not silent:
                    print(f"Mirror failed ({exc}), trying next...")

    raise RuntimeError(
        "Failed to download and extract FFmpeg binaries from all mirrors:\n"
        + "\n".join(errors)
    )


def ensure_app_icon(ico_path: Path) -> Path | None:
    """Generate multi-size StreamVault.ico matching the Lucide 'hard-drive-download' badge."""
    if ico_path.is_file() and ico_path.stat().st_size > 1024:
        return ico_path

    try:
        from PIL import Image, ImageDraw, ImageOps
    except ImportError:
        return None

    ico_path.parent.mkdir(parents=True, exist_ok=True)
    S = 512
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Diagonal Windows 11 Fluent blue gradient rounded squircle (C-accelerated)
    gy = Image.linear_gradient("L").resize((S, S), Image.Resampling.BILINEAR)
    gx = gy.transpose(Image.Transpose.TRANSPOSE)
    t_img = Image.blend(gy, gx, 0.5)
    grad = ImageOps.colorize(t_img, black=(0, 95, 184), white=(96, 205, 255)).convert("RGBA")

    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    margin = int(S * 0.04)
    radius = int(S * 0.24)
    md.rounded_rectangle([margin, margin, S - margin, S - margin], radius=radius, fill=255)
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [margin, margin, S - margin, S - margin],
        radius=radius,
        outline=(255, 255, 255, 65),
        width=max(2, int(S * 0.025)),
    )

    # Lucide 'hard-drive-download' (24x24 viewBox) mapped into inner padding
    pad = S * 0.22
    scale = (S - 2.0 * pad) / 24.0
    sw = max(4, int(round(2.2 * scale)))

    def pt(vx: float, vy: float) -> tuple[float, float]:
        return (pad + vx * scale, pad + vy * scale)

    # Shaft: M12 2v8
    draw.line([pt(12, 2), pt(12, 10)], fill=(255, 255, 255, 255), width=sw)
    # Chevron: m15 7-3 3-3-3
    draw.line([pt(15, 7), pt(12, 10), pt(9, 7)], fill=(255, 255, 255, 255), width=sw, joint="curve")
    # Rounded cap circles on arrow tips for crisp Lucide round-cap look
    r_cap = sw / 2.0
    for vx, vy in ((12, 2), (12, 10), (15, 7), (9, 7)):
        px, py = pt(vx, vy)
        draw.ellipse([px - r_cap, py - r_cap, px + r_cap, py + r_cap], fill=(255, 255, 255, 255))

    # Drive body: rect x=2 y=14 width=20 height=8 rx=2
    x0, y0 = pt(2, 14)
    x1, y1 = pt(22, 22)
    draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=2.0 * scale,
        outline=(255, 255, 255, 255),
        width=sw,
    )
    # LED dots: (6, 18) and (10, 18)
    for vx, vy in ((6, 18), (10, 18)):
        px, py = pt(vx, vy)
        draw.ellipse([px - r_cap, py - r_cap, px + r_cap, py + r_cap], fill=(255, 255, 255, 255))

    img.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return ico_path


def build(silent: bool = False, skip_deps: bool = False) -> None:
    if not skip_deps:
        ensure_dependencies(silent=silent)
    ensure_ffmpeg(silent=silent)
    ico_path = ensure_app_icon(ROOT / "build_app" / "streamvault.ico")
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onefile",
        "--log-level",
        "WARN" if silent else "INFO",
        f"--paths={ROOT}",
        "--name",
        "StreamVault",
        f"--distpath={ROOT / 'dist'}",
        f"--workpath={ROOT / 'build_app'}",
        f"--specpath={ROOT / 'build_app'}",
    ]
    sep = ";" if os.name == "nt" else ":"
    for bin_name in (f"ffmpeg{EXE_EXT}", f"ffprobe{EXE_EXT}"):
        bp = BIN_DIR / bin_name
        if not _is_valid_binary(bp):
            raise RuntimeError(f"Missing required FFmpeg binary for bundling: {bp}")
        cmd.append(f"--add-binary={bp}{sep}.")
    if ico_path and ico_path.is_file():
        cmd.append(f"--icon={ico_path}")
    cmd.append(str(ROOT / "app.py"))

    run_kw: dict = {"check": True}
    if os.name == "nt":
        run_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if silent:
        run_kw["stdout"] = subprocess.DEVNULL
        run_kw["stderr"] = subprocess.PIPE
    subprocess.run(cmd, **run_kw)
    if not silent:
        print(
            f"Built all-in-one StreamVault{EXE_EXT} ->",
            ROOT / "dist" / f"StreamVault{EXE_EXT}",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build StreamVault single-file executable.")
    parser.add_argument("--silent", action="store_true", help="Suppress console output.")
    parser.add_argument(
        "--skip-deps",
        action="store_true",
        help="Skip Python dependency check/installation step.",
    )
    args = parser.parse_args()
    build(silent=args.silent, skip_deps=args.skip_deps)
