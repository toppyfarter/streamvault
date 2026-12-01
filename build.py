from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN_DIR = ROOT / "bin"
REQUIREMENTS_FILE = ROOT / "requirements.txt"
FFMPEG_URLS = [
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
]


def _ensure_pip() -> None:
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        print("Bootstrapping pip...")
        subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"], check=True)


def ensure_dependencies() -> None:
    """Automatically download and install required Python packages and PyInstaller before compiling."""
    print("[1/3] Checking and downloading required Python dependencies...")
    _ensure_pip()

    cmd = [sys.executable, "-m", "pip", "install", "--upgrade"]
    if REQUIREMENTS_FILE.is_file():
        cmd += ["-r", str(REQUIREMENTS_FILE)]
    else:
        cmd += [
            "PySide6>=6.7.0",
            "yt-dlp>=2024.8.0",
            "requests>=2.31.0",
            "mutagen>=1.47.0",
            "pillow>=10.0.0",
        ]
    cmd.append("pyinstaller>=6.10.0")
    subprocess.run(cmd, check=True)
    print("All required dependencies are installed.")


def _download_file(url: str, dest: Path) -> None:
    try:
        import requests  # Imported only after ensure_dependencies() completes

        with requests.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        f.write(chunk)
        return
    except ImportError:
        pass

    req = urllib.request.Request(url, headers={"User-Agent": "StreamVault-Builder/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)


def ensure_ffmpeg() -> None:
    print("[2/3] Checking FFmpeg binaries...")
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = BIN_DIR / "ffmpeg.exe"
    ffprobe_exe = BIN_DIR / "ffprobe.exe"
    if ffmpeg_exe.is_file() and ffprobe_exe.is_file():
        print("FFmpeg binaries already present in bin/.")
        return

    print("Downloading FFmpeg binaries to bundle into StreamVault.exe...")
    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = Path(tmpdir) / "ffmpeg.zip"
        downloaded = False
        for url in FFMPEG_URLS:
            try:
                print(f"Fetching {url}...")
                _download_file(url, zip_path)
                downloaded = True
                break
            except Exception as exc:
                print(f"Mirror failed ({exc}), trying next...")

        if not downloaded or not zip_path.is_file():
            raise RuntimeError("Failed to download FFmpeg binaries from all mirrors.")

        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                base = Path(member).name.lower()
                if base in ("ffmpeg.exe", "ffprobe.exe"):
                    with zf.open(member) as src_f, open(BIN_DIR / base, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)

    if not (ffmpeg_exe.is_file() and ffprobe_exe.is_file()):
        raise RuntimeError("FFmpeg archive did not contain ffmpeg.exe and ffprobe.exe.")
    print("FFmpeg binaries extracted to bin/.")


def _collect_windows_vc_runtime_args(sep: str) -> list[str]:
    if sys.platform != "win32":
        return []
    import os

    dll_names = (
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "msvcp140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
        "concrt140.dll",
    )
    search_dirs = [
        Path(sys.executable).resolve().parent,
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",
    ]
    args: list[str] = []
    seen: set[str] = set()
    for name in dll_names:
        for base in search_dirs:
            cand = base / name
            if cand.is_file() and name not in seen:
                seen.add(name)
                args.append(f"--add-binary={cand}{sep}.")
                break
    return args


def build() -> None:
    ensure_dependencies()
    ensure_ffmpeg()

    print("[3/3] Compiling StreamVault.exe with PyInstaller...")
    sep = ";" if sys.platform == "win32" else ":"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onefile",
        f"--paths={ROOT}",
        "--name",
        "StreamVault",
        f"--distpath={ROOT / 'dist'}",
        f"--workpath={ROOT / 'build_app'}",
        f"--specpath={ROOT / 'build_app'}",
        "--collect-submodules=mutagen",
        "--collect-submodules=PIL",
        "--collect-binaries=PySide6",
        "--collect-binaries=shiboken6",
        "--collect-data=PySide6",
        "--hidden-import=PySide6.QtCore",
        "--hidden-import=PySide6.QtGui",
        "--hidden-import=PySide6.QtWidgets",
        "--hidden-import=shiboken6",
        f"--add-binary={BIN_DIR / 'ffmpeg.exe'}{sep}.",
        f"--add-binary={BIN_DIR / 'ffprobe.exe'}{sep}.",
        *_collect_windows_vc_runtime_args(sep),
        str(ROOT / "app.py"),
    ]
    subprocess.run(cmd, check=True)
    print("Built all-in-one StreamVault.exe ->", ROOT / "dist" / "StreamVault.exe")


if __name__ == "__main__":
    build()
