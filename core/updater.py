from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from core.config import APP_VERSION, get_app_dir

GITHUB_REPO = "toppyfarter/streamvault"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_LIST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=1"
API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": f"StreamVault/{APP_VERSION}",
}
DOWNLOAD_HEADERS = {
    "User-Agent": f"StreamVault/{APP_VERSION}",
    "Accept": "*/*",
}


@dataclass
class ReleaseInfo:
    tag: str
    version: tuple[int, ...]
    asset_name: str
    download_url: str
    size_bytes: int = 0


def parse_version(tag: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", tag or "")
    if not nums:
        return (0,)
    return tuple(int(n) for n in nums)


def is_newer_version(remote_tag: str, local_version: str = APP_VERSION) -> bool:
    r = list(parse_version(remote_tag))
    l = list(parse_version(local_version))
    max_len = max(len(r), len(l))
    r.extend([0] * (max_len - len(r)))
    l.extend([0] * (max_len - len(l)))
    return tuple(r) > tuple(l)


def _pick_release_asset(assets: list[dict]) -> dict | None:
    exes = [a for a in assets if str(a.get("name", "")).lower().endswith(".exe")]
    for a in exes:
        nm = str(a.get("name", "")).lower()
        if "streamvault" in nm and "uninstall" not in nm and "setup" not in nm:
            return a
    for a in exes:
        if "uninstall" not in str(a.get("name", "")).lower():
            return a
    if exes:
        return exes[0]
    return assets[0] if assets else None


def fetch_latest_release(timeout: float = 8.0) -> ReleaseInfo | None:
    """Query GitHub Releases for the latest StreamVault release asset."""
    data: dict | None = None
    resp = requests.get(LATEST_RELEASE_API, headers=API_HEADERS, timeout=timeout)
    if resp.status_code == 404:
        list_resp = requests.get(RELEASES_LIST_API, headers=API_HEADERS, timeout=timeout)
        list_resp.raise_for_status()
        items = list_resp.json()
        if isinstance(items, list) and items:
            data = items[0]
    else:
        resp.raise_for_status()
        data = resp.json()

    if not isinstance(data, dict):
        return None

    tag = str(data.get("tag_name") or data.get("name") or "").strip()
    assets = data.get("assets") or []
    asset = _pick_release_asset(assets)
    if not asset or not asset.get("browser_download_url"):
        return None

    return ReleaseInfo(
        tag=tag or "latest",
        version=parse_version(tag),
        asset_name=str(asset.get("name") or "StreamVault.exe"),
        download_url=str(asset["browser_download_url"]),
        size_bytes=int(asset.get("size") or 0),
    )


def _get_writable_staging_dir() -> Path:
    app_dir = get_app_dir()
    try:
        app_dir.mkdir(parents=True, exist_ok=True)
        probe = app_dir / ".sv_write_test"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return app_dir
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "StreamVault_update"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def download_release_asset(
    release: ReleaseInfo,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    max_retries: int = 5,
) -> Path:
    """Download the release binary with Range resume, stall recovery, and size verification."""
    staging_dir = _get_writable_staging_dir()
    staging_path = staging_dir / f"{release.asset_name}.sv_update"
    staging_path.unlink(missing_ok=True)

    expected_total = max(0, int(release.size_bytes or 0))
    done = 0
    last_error: Exception | None = None

    with requests.Session() as session:
        for attempt in range(max_retries):
            if should_cancel and should_cancel():
                staging_path.unlink(missing_ok=True)
                raise InterruptedError("Cancelled")

            req_headers = dict(DOWNLOAD_HEADERS)
            file_mode = "wb"
            if done > 0:
                req_headers["Range"] = f"bytes={done}-"
                file_mode = "ab"

            try:
                with session.get(
                    release.download_url,
                    headers=req_headers,
                    stream=True,
                    timeout=(10, 20),
                ) as r:
                    if r.status_code == 416 and expected_total > 0 and done >= expected_total:
                        break
                    r.raise_for_status()

                    if done > 0 and r.status_code != 206:
                        # Server ignored Range header; restart clean from byte 0
                        done = 0
                        file_mode = "wb"

                    content_len = int(r.headers.get("content-length") or 0)
                    if r.status_code == 206:
                        content_range = r.headers.get("content-range") or ""
                        m = re.search(r"/(\d+)$", content_range)
                        if m:
                            expected_total = int(m.group(1))
                        elif expected_total == 0 and content_len > 0:
                            expected_total = done + content_len
                    elif content_len > 0:
                        expected_total = content_len

                    with open(staging_path, file_mode) as f:
                        for chunk in r.iter_content(chunk_size=262144):
                            if should_cancel and should_cancel():
                                raise InterruptedError("Cancelled")
                            if not chunk:
                                continue
                            f.write(chunk)
                            done += len(chunk)
                            if on_progress:
                                on_progress(done, expected_total)

                if expected_total <= 0 or done >= expected_total:
                    if on_progress and expected_total > 0:
                        on_progress(expected_total, expected_total)
                    return staging_path

                last_error = IOError(
                    f"Download ended early ({done}/{expected_total} bytes)"
                )
            except InterruptedError:
                staging_path.unlink(missing_ok=True)
                raise
            except (requests.RequestException, OSError) as exc:
                last_error = exc

            if attempt + 1 < max_retries:
                time.sleep(min(4.0, 0.75 * (attempt + 1)))

    staging_path.unlink(missing_ok=True)
    raise RuntimeError(f"Failed to download {release.asset_name}: {last_error}")


def apply_update_and_restart(staging_path: Path, asset_name: str) -> None:
    """Replace/delete the old executable and launch the newly downloaded release."""
    is_frozen = getattr(sys, "frozen", False)
    if is_frozen and os.name == "nt":
        current_exe = Path(sys.executable).resolve()
        target_exe = current_exe.parent / asset_name
        pid = os.getpid()

        bat_fd, bat_path_str = tempfile.mkstemp(prefix="sv_upd_", suffix=".bat")
        bat_path = Path(bat_path_str)
        os.close(bat_fd)

        script = (
            "@echo off\r\n"
            "setlocal\r\n"
            ":waitloop\r\n"
            f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul\r\n'
            "if not errorlevel 1 (\r\n"
            "  timeout /t 1 /nobreak >nul\r\n"
            "  goto waitloop\r\n"
            ")\r\n"
            f'if exist "{current_exe}" del /f /q "{current_exe}"\r\n'
            f'if exist "{target_exe}" del /f /q "{target_exe}"\r\n'
            f'copy /y "{staging_path}" "{target_exe}" >nul\r\n'
            f'if exist "{target_exe}" (\r\n'
            f'  del /f /q "{staging_path}" >nul 2>&1\r\n'
            f'  start "" "{target_exe}"\r\n'
            ") else (\r\n"
            f'  move /y "{staging_path}" "{target_exe}"\r\n'
            f'  start "" "{target_exe}"\r\n'
            ")\r\n"
            f'del /f /q "{bat_path}"\r\n'
        )
        bat_path.write_text(script, encoding="utf-8")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            creationflags=creationflags,
            close_fds=True,
        )
        return

    final_path = get_app_dir() / asset_name
    try:
        if final_path.exists() and final_path != staging_path:
            final_path.unlink(missing_ok=True)
        os.replace(staging_path, final_path)
    except OSError:
        final_path = staging_path.with_name(asset_name)
        if final_path.exists() and final_path != staging_path:
            final_path.unlink(missing_ok=True)
        os.replace(staging_path, final_path)

    if os.name == "nt" and final_path.suffix.lower() == ".exe":
        subprocess.Popen([str(final_path)], close_fds=True)
    else:
        subprocess.Popen([sys.executable, str(get_app_dir() / "app.py")], close_fds=True)
