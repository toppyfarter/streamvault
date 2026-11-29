# StreamVault
A Windows 11 Spotify & YouTube downloader built with PySide6, `yt-dlp`, and `FFmpeg`.

## Running from Source
1. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
2. Launch the app:
   ```powershell
   python app.py
   ```

## Building the Standalone EXE
To build `dist\StreamVault.exe` (automatically bundles `FFmpeg` into a single `.exe`):
```powershell
python build.py
```
Use `python build.py --silent` for headless/silent builds.
