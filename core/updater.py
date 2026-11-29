from __future__ import annotations

import base64
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from core.config import APP_VERSION, find_binary, get_app_dir

GITHUB_REPO = "toppyfarter/streamvault"
GITHUB_BRANCH = "main"
REPO_TREE_URL = f"https://github.com/{GITHUB_REPO}/tree/{GITHUB_BRANCH}"
MAIN_CONFIG_RAW_URL = (
    f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/core/config.py"
)
MAIN_CONFIG_API_URL = (
    f"https://api.github.com/repos/{GITHUB_REPO}/contents/core/config.py?ref={GITHUB_BRANCH}"
)
MAIN_COMMIT_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"
MAIN_SOURCE_ZIP = (
    f"https://github.com/{GITHUB_REPO}/archive/refs/heads/{GITHUB_BRANCH}.zip"
)

HEADERS = {
    "Accept": "application/vnd.github+json",
    "Cache-Control": "no-cache",
    "User-Agent": f"StreamVault/{APP_VERSION}",
}

_VERSION_RE = re.compile(r"""^APP_VERSION\s*=\s*["']([^"']+)["']""", re.MULTILINE)


@dataclass
class MainSourceInfo:
    tag: str
    version: tuple[int, ...]
    asset_name: str
    download_url: str
    version_str: str = ""
    commit_sha: str = ""
    size_bytes: int = 0


# Backwards-compatible alias
ReleaseInfo = MainSourceInfo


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


def _silent_subprocess_kwargs() -> dict:
    kw: dict = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kw["startupinfo"] = si
    return kw


def _fetch_remote_config_text(timeout: float) -> str:
    bust = f"?_ts={int(time.time())}"
    try:
        resp = requests.get(
            f"{MAIN_CONFIG_RAW_URL}{bust}",
            headers={"Cache-Control": "no-cache", "User-Agent": HEADERS["User-Agent"]},
            timeout=timeout,
        )
        if resp.ok and "APP_VERSION" in resp.text:
            return resp.text
    except Exception:
        pass

    api_resp = requests.get(MAIN_CONFIG_API_URL, headers=HEADERS, timeout=timeout)
    api_resp.raise_for_status()
    payload = api_resp.json()
    content_b64 = str(payload.get("content") or "")
    if content_b64:
        return base64.b64decode(content_b64).decode("utf-8", errors="replace")
    raise RuntimeError("Could not read core/config.py from main branch.")


def fetch_main_source_info(
    timeout: float = 6.0,
    allow_unverified_fallback: bool = False,
) -> MainSourceInfo | None:
    """Inspect Python sources on GitHub main branch (`toppyfarter/streamvault/tree/main`)."""
    ver_str = ""
    try:
        cfg_text = _fetch_remote_config_text(timeout=timeout)
        m = _VERSION_RE.search(cfg_text)
        if m:
            ver_str = m.group(1).strip()
    except Exception:
        if not allow_unverified_fallback:
            raise

    commit_sha = ""
    try:
        c_resp = requests.get(
            MAIN_COMMIT_API_URL,
            headers=HEADERS,
            timeout=min(timeout, 3.5),
        )
        if c_resp.ok:
            commit_sha = str(c_resp.json().get("sha") or "")[:7]
    except Exception:
        pass

    if not ver_str and not allow_unverified_fallback:
        return None

    exe_name = "StreamVault.exe" if os.name == "nt" else "StreamVault"
    tag = f"v{ver_str}" if ver_str else (commit_sha or GITHUB_BRANCH)
    return MainSourceInfo(
        tag=tag,
        version=parse_version(ver_str),
        asset_name=exe_name,
        download_url=MAIN_SOURCE_ZIP,
        version_str=ver_str,
        commit_sha=commit_sha,
    )


def fetch_latest_release(
    timeout: float = 6.0,
    include_main_fallback: bool = False,
) -> MainSourceInfo | None:
    """Compatibility wrapper: fetches exclusively from `main` branch Python sources."""
    return fetch_main_source_info(
        timeout=timeout,
        allow_unverified_fallback=include_main_fallback,
    )


def _find_python_executable() -> str:
    """Locate a Python 3 interpreter to update dependencies or run build.py silently."""
    if not getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        if exe.is_file():
            return str(exe)

    silent_kw = _silent_subprocess_kwargs()

    for cmd in ("python", "python3"):
        found = shutil.which(cmd)
        if found and Path(found).is_file():
            try:
                out = subprocess.check_output(
                    [found, "-c", "import sys; print(sys.executable)"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=5,
                    **silent_kw,
                ).strip()
                if out and Path(out).is_file():
                    return out
            except Exception:
                pass

    py_launcher = shutil.which("py")
    if py_launcher:
        try:
            out = subprocess.check_output(
                [py_launcher, "-3", "-c", "import sys; print(sys.executable)"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
                **silent_kw,
            ).strip()
            if out and Path(out).is_file():
                return out
        except Exception:
            pass

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        patterns = [
            os.path.join(local_app, "Programs", "Python", "Python3*", "python.exe"),
            r"C:\Python3*\python.exe",
            os.path.join(prog_files, "Python3*", "python.exe"),
        ]
        for pat in patterns:
            matches = sorted(glob.glob(pat), reverse=True)
            for m in matches:
                if Path(m).is_file():
                    return m

    raise RuntimeError(
        "Python 3 is required on this system to update StreamVault from source."
    )


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    for member in zf.infolist():
        rel_path = Path(member.filename)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise RuntimeError(f"Unsafe path in source archive: {member.filename}")
        target = (dest_root / rel_path).resolve()
        if dest_root != target and dest_root not in target.parents:
            raise RuntimeError(f"Archive path escapes extraction directory: {member.filename}")
        if member.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)


def _locate_source_root(extract_dir: Path) -> Path:
    if (extract_dir / "app.py").is_file() and (extract_dir / "core").is_dir():
        return extract_dir
    for child in extract_dir.iterdir():
        if child.is_dir() and (child / "app.py").is_file() and (child / "core").is_dir():
            return child
    for candidate in extract_dir.rglob("app.py"):
        if (candidate.parent / "core").is_dir():
            return candidate.parent
    raise RuntimeError("Downloaded repository archive does not contain StreamVault Python sources.")


def _ffmpeg_cache_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "StreamVault" / "cache" / "bin"


def _seed_existing_ffmpeg(src_dir: Path) -> None:
    """Copy already-available or cached ffmpeg/ffprobe into src_dir/bin to speed up silent builds."""
    bin_dir = src_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    meipass = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "_MEIPASS", None) else None
    cache_dir = _ffmpeg_cache_dir()

    for tool in ("ffmpeg", "ffprobe"):
        exe_name = f"{tool}.exe" if os.name == "nt" else tool
        dst = bin_dir / exe_name
        if dst.is_file() and dst.stat().st_size >= 100 * 1024:
            continue
        candidates: list[Path] = []
        if meipass:
            candidates.append(meipass / exe_name)
        candidates.append(cache_dir / exe_name)
        found = find_binary(tool)
        if found:
            candidates.append(Path(found))
        for cand in candidates:
            if cand.is_file() and cand.stat().st_size >= 100 * 1024:
                try:
                    shutil.copy2(cand, dst)
                    break
                except Exception:
                    pass


def _run_silent_command(
    cmd: list[str],
    cwd: Path,
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[int, str]:
    """Execute a command with no visible console window and poll for cancellation."""
    kw = _silent_subprocess_kwargs()
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kw,
    )
    output_chunks: list[str] = []

    while proc.poll() is None:
        if is_cancelled and is_cancelled():
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
            raise InterruptedError("Cancelled")
        time.sleep(0.2)

    if proc.stdout:
        rem = proc.stdout.read()
        if rem:
            output_chunks.append(rem)
    return proc.returncode or 0, "".join(output_chunks)


def _sync_python_sources(src_dir: Path, dst_dir: Path) -> None:
    """Replace local Python source files in-place from extracted main branch snapshot."""
    dst_dir.mkdir(parents=True, exist_ok=True)

    for rel_file in ("app.py", "build.py", "requirements.txt", "README.md"):
        src_f = src_dir / rel_file
        if src_f.is_file():
            shutil.copy2(src_f, dst_dir / rel_file)

    for pkg_dir in ("core", "ui"):
        s_pkg = src_dir / pkg_dir
        d_pkg = dst_dir / pkg_dir
        if not s_pkg.is_dir():
            continue
        d_pkg.mkdir(parents=True, exist_ok=True)
        # Clear stale __pycache__ bytecode
        pycache = d_pkg / "__pycache__"
        if pycache.is_dir():
            shutil.rmtree(pycache, ignore_errors=True)
        for py_file in s_pkg.glob("*.py"):
            shutil.copy2(py_file, d_pkg / py_file.name)


def _ensure_python_deps(
    python_exe: str,
    src_dir: Path,
    need_pyinstaller: bool,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    check_script = (
        "import importlib.util, sys; "
        "pairs = [('PySide6','PySide6>=6.7.0'),('yt_dlp','yt-dlp>=2024.8.0'),"
        "('requests','requests>=2.31.0'),('mutagen','mutagen>=1.47.0'),('PIL','pillow>=10.0.0')]; "
        + ("pairs.append(('PyInstaller','pyinstaller')); " if need_pyinstaller else "")
        + "missing = [pkg for mod, pkg in pairs if importlib.util.find_spec(mod) is None]; "
        "print('\\n'.join(missing)); "
        "sys.exit(0 if not missing else 1)"
    )

    check_code, missing_out = _run_silent_command(
        [python_exe, "-c", check_script],
        cwd=src_dir,
        is_cancelled=is_cancelled,
    )
    if check_code == 0:
        return

    missing_pkgs = [line.strip() for line in missing_out.splitlines() if line.strip()]
    cache_dir = _ffmpeg_cache_dir().parent / "pip"
    cache_dir.mkdir(parents=True, exist_ok=True)
    install_cmd = [
        python_exe,
        "-m",
        "pip",
        "install",
        "--quiet",
        "--prefer-binary",
        "--disable-pip-version-check",
        "--no-input",
        "--cache-dir",
        str(cache_dir),
    ]
    req_file = src_dir / "requirements.txt"
    expected_total = 6 if need_pyinstaller else 5
    if (not missing_pkgs or len(missing_pkgs) == expected_total) and req_file.is_file():
        install_cmd.extend(["-r", str(req_file)])
        if need_pyinstaller:
            install_cmd.append("pyinstaller")
    else:
        install_cmd.extend(missing_pkgs)

    rc, out = _run_silent_command(install_cmd, cwd=src_dir, is_cancelled=is_cancelled)
    if rc != 0:
        raise RuntimeError(f"Failed to install Python dependencies:\n{out[-400:]}")


def download_source_and_build(
    release: MainSourceInfo,
    on_progress: Callable[[int, int], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[Path, str]:
    """Download `main` branch Python sources and either sync Python files or silently build .exe."""
    work_dir = Path(tempfile.mkdtemp(prefix="sv_main_src_"))
    try:
        zip_path = work_dir / "main.zip"
        with requests.Session() as sess:
            with sess.get(
                release.download_url,
                headers={"User-Agent": HEADERS["User-Agent"], "Cache-Control": "no-cache"},
                stream=True,
                timeout=(10, 60),
            ) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or release.size_bytes or 0)
                done = 0
                with open(zip_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 512):
                        if is_cancelled and is_cancelled():
                            raise InterruptedError("Cancelled")
                        if chunk:
                            f.write(chunk)
                            done += len(chunk)
                            if on_progress:
                                on_progress(done, total)

        if on_stage:
            on_stage("upd_extracting")

        extract_dir = work_dir / "extracted"
        with zipfile.ZipFile(zip_path, "r") as zf:
            _safe_extract_zip(zf, extract_dir)

        src_dir = _locate_source_root(extract_dir)
        python_exe = _find_python_executable()
        is_frozen = getattr(sys, "frozen", False)

        if not is_frozen:
            # Running directly from Python source (`python app.py`): update source files in-place
            if on_stage:
                on_stage("upd_updating_src")
            app_dir = get_app_dir()
            _sync_python_sources(src_dir, app_dir)
            _ensure_python_deps(
                python_exe,
                app_dir,
                need_pyinstaller=False,
                is_cancelled=is_cancelled,
            )
            return app_dir / "app.py", "source"

        # Running as compiled executable: rebuild silently from main branch Python sources
        _seed_existing_ffmpeg(src_dir)
        if on_stage:
            on_stage("upd_building")

        _ensure_python_deps(
            python_exe,
            src_dir,
            need_pyinstaller=True,
            is_cancelled=is_cancelled,
        )

        if not (src_dir / "build.py").is_file():
            raise RuntimeError("build.py was not found in the main branch Python sources.")

        rc, out = _run_silent_command(
            [python_exe, str(src_dir / "build.py"), "--silent", "--skip-deps"],
            cwd=src_dir,
            is_cancelled=is_cancelled,
        )
        if rc != 0 and "unrecognized arguments" in out:
            rc, out = _run_silent_command(
                [python_exe, str(src_dir / "build.py"), "--silent"],
                cwd=src_dir,
                is_cancelled=is_cancelled,
            )
            if rc != 0 and "unrecognized arguments: --silent" in out:
                rc, out = _run_silent_command(
                    [python_exe, str(src_dir / "build.py")],
                    cwd=src_dir,
                    is_cancelled=is_cancelled,
                )
        if rc != 0:
            raise RuntimeError(f"Silent build failed (exit {rc}):\n{out[-400:]}")

        built_name = "StreamVault.exe" if os.name == "nt" else "StreamVault"
        built_exe = src_dir / "dist" / built_name
        if not built_exe.is_file():
            exes = list((src_dir / "dist").glob("StreamVault*"))
            if not exes:
                raise RuntimeError("Builder finished without producing StreamVault executable.")
            built_exe = exes[0]
            built_name = built_exe.name

        app_dir = get_app_dir()
        app_dir.mkdir(parents=True, exist_ok=True)
        staging_path = app_dir / f"{built_name}.sv_update"
        if staging_path.exists():
            staging_path.unlink(missing_ok=True)
        shutil.copy2(built_exe, staging_path)
        return staging_path, built_name
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def apply_update_and_restart(staging_path: Path, asset_name: str) -> None:
    """Replace old executable (or restart updated Python source) cleanly."""
    if asset_name == "source" or not getattr(sys, "frozen", False):
        app_py = get_app_dir() / "app.py"
        if os.name == "nt":
            # Use pythonw if available so no console flashes on Python source restart
            py_path = Path(sys.executable)
            pyw = py_path.with_name("pythonw.exe")
            launcher = str(pyw if pyw.is_file() else py_path)
            subprocess.Popen(
                [launcher, str(app_py)],
                cwd=str(get_app_dir()),
                close_fds=True,
                **_silent_subprocess_kwargs(),
            )
        else:
            subprocess.Popen(
                [sys.executable, str(app_py)],
                cwd=str(get_app_dir()),
                close_fds=True,
            )
        return

    if os.name == "nt":
        current_exe = Path(sys.executable).resolve()
        target_exe = current_exe.parent / asset_name
        pid = os.getpid()

        bat_fd, bat_path_str = tempfile.mkstemp(prefix="sv_upd_", suffix=".bat")
        bat_path = Path(bat_path_str)
        os.close(bat_fd)

        # Wait for current PID to exit, delete old exe, move newly built file into place, launch, self-delete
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
            f'move /y "{staging_path}" "{target_exe}"\r\n'
            f'start "" "{target_exe}"\r\n'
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

    # POSIX frozen binary swap
    current_exe = Path(sys.executable).resolve()
    target_exe = current_exe.parent / asset_name
    if target_exe.exists() and target_exe != staging_path:
        target_exe.unlink(missing_ok=True)
    staging_path.rename(target_exe)
    try:
        os.chmod(target_exe, 0o755)
    except Exception:
        pass
    subprocess.Popen([str(target_exe)], close_fds=True)
