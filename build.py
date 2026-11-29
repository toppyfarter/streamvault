import argparse
import os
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


def ensure_ffmpeg(silent: bool = False) -> None:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = BIN_DIR / "ffmpeg.exe"
    ffprobe_exe = BIN_DIR / "ffprobe.exe"
    if ffmpeg_exe.is_file() and ffprobe_exe.is_file():
        return

    # Reuse binaries already on PATH if available
    for name, dst in (("ffmpeg", ffmpeg_exe), ("ffprobe", ffprobe_exe)):
        found = shutil.which(name)
        if found and Path(found).is_file() and not dst.is_file():
            try:
                shutil.copy2(found, dst)
            except Exception:
                pass
    if ffmpeg_exe.is_file() and ffprobe_exe.is_file():
        return

    if not silent:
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
                if not silent:
                    print(f"Mirror failed ({exc}), trying next...")

        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                base = Path(member).name.lower()
                if base in ("ffmpeg.exe", "ffprobe.exe"):
                    with zf.open(member) as src_f, open(BIN_DIR / base, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)


def ensure_app_icon(ico_path: Path) -> Path | None:
    """Generate multi-size StreamVault.ico matching the Lucide 'hard-drive-download' badge."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    ico_path.parent.mkdir(parents=True, exist_ok=True)
    S = 512
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Diagonal Windows 11 Fluent blue gradient rounded squircle
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gpx = grad.load()
    c0 = (0, 95, 184)
    c1 = (96, 205, 255)
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2.0 * (S - 1))
            r = int(c0[0] + (c1[0] - c0[0]) * t)
            g = int(c0[1] + (c1[1] - c0[1]) * t)
            b = int(c0[2] + (c1[2] - c0[2]) * t)
            gpx[x, y] = (r, g, b, 255)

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


def build(silent: bool = False) -> None:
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
    for bin_name in ("ffmpeg.exe", "ffprobe.exe"):
        bp = BIN_DIR / bin_name
        if bp.is_file():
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
        print("Built all-in-one StreamVault.exe ->", ROOT / "dist" / "StreamVault.exe")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build StreamVault single-file executable.")
    parser.add_argument("--silent", action="store_true", help="Suppress console output.")
    args = parser.parse_args()
    build(silent=args.silent)
