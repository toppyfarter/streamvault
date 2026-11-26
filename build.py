"""PyInstaller build script to produce a single all-in-one StreamVault.exe with FFmpeg bundled."""

import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
BIN_DIR = ROOT / "bin"
FFMPEG_URLS = [
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
]


def ensure_ffmpeg() -> None:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = BIN_DIR / "ffmpeg.exe"
    ffprobe_exe = BIN_DIR / "ffprobe.exe"
    if ffmpeg_exe.is_file() and ffprobe_exe.is_file():
        return

    print("Downloading FFmpeg binaries to bundle into StreamVault.exe...")
    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = Path(tmpdir) / "ffmpeg.zip"
        for url in FFMPEG_URLS:
            try:
                with requests.get(url, stream=True, timeout=30) as r:
                    r.raise_for_status()
                    with open(zip_path, "wb") as f:
                        for chunk in r.iter_content(chunk_size=1024 * 256):
                            if chunk:
                                f.write(chunk)
                break
            except Exception as exc:
                print(f"Mirror failed ({exc}), trying next...")

        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                base = Path(member).name.lower()
                if base in ("ffmpeg.exe", "ffprobe.exe"):
                    with zf.open(member) as src_f, open(BIN_DIR / base, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)


def build() -> None:
    ensure_ffmpeg()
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
        f"--add-binary={BIN_DIR / 'ffmpeg.exe'};.",
        f"--add-binary={BIN_DIR / 'ffprobe.exe'};.",
        str(ROOT / "app.py"),
    ]
    subprocess.run(cmd, check=True)
    print("Built all-in-one StreamVault.exe ->", ROOT / "dist" / "StreamVault.exe")


if __name__ == "__main__":
    build()
