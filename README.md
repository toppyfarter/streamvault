# StreamVault
A Windows 11 Spotify & YouTube downloader built with PySide6, `yt-dlp`, and `FFmpeg`.

## Quick Start
Just head to Release and grab the executable

## Running from Source
1. Install dependencies:
   ```powershell
   pip install -r sources\requirements.txt
   ```
2. Launch the app:
   ```powershell
   python sources\app.py
   ```
## Building the Standalone EXE
To rebuild `sources\dist\StreamVault.exe` (automatically downloads `FFmpeg` if not present in `sources\bin\` and bundles everything into a single `.exe`):
```powershell
python sources\build.py
```
