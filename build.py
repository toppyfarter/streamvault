"""PyInstaller build script to produce compiled StreamVault.exe and StreamVaultSetup.exe."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SETUP_DIR = ROOT.parent / "setup"


def build() -> None:
    common = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onefile",
        f"--paths={ROOT}",
    ]

    # 1. Build compiled main application: sources/dist/StreamVault.exe
    subprocess.run(
        common
        + [
            "--name",
            "StreamVault",
            f"--distpath={ROOT / 'dist'}",
            f"--workpath={ROOT / 'build_app'}",
            f"--specpath={ROOT / 'build_app'}",
            str(ROOT / "app.py"),
        ],
        check=True,
    )

    compiled_app = ROOT / "dist" / "StreamVault.exe"
    if not compiled_app.is_file():
        raise FileNotFoundError(f"Expected compiled app at {compiled_app}")

    # 2. Build setup/StreamVaultSetup.exe with StreamVault.exe embedded inside
    subprocess.run(
        common
        + [
            "--name",
            "StreamVaultSetup",
            f"--distpath={SETUP_DIR}",
            f"--workpath={ROOT / 'build_setup'}",
            f"--specpath={ROOT / 'build_setup'}",
            f"--add-data={compiled_app};.",
            str(SETUP_DIR / "setup_app.py"),
        ],
        check=True,
    )

    print("Built compiled StreamVault.exe ->", compiled_app)
    print("Built standalone StreamVaultSetup.exe ->", SETUP_DIR / "StreamVaultSetup.exe")


if __name__ == "__main__":
    build()
