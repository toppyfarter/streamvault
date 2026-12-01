@echo off
setlocal EnableExtensions EnableDelayedExpansion

title StreamVault — Local Python App Setup & Launcher
cd /d "%~dp0"

set "BIN_DIR=%~dp0bin"
set "VENV_DIR=%~dp0.venv"
set "FFMPEG_EXE=%BIN_DIR%\ffmpeg.exe"
set "FFPROBE_EXE=%BIN_DIR%\ffprobe.exe"

echo ==============================================================
echo   StreamVault — Local Python Environment Setup
echo   ^(Downloads Python, FFmpeg, and dependencies for app.py^)
echo ==============================================================
echo.

:: ------------------------------------------------------------------
:: 1. Ensure Visual C++ Runtime & Python 3.10+
:: ------------------------------------------------------------------
echo [1/4] Checking Visual C++ Runtime ^& Python...
set "VCREDIST_OK=0"
reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" /v Installed 2>nul | find "0x1" >nul
if not errorlevel 1 (
    if exist "%SystemRoot%\System32\vcruntime140.dll" if exist "%SystemRoot%\System32\vcruntime140_1.dll" if exist "%SystemRoot%\System32\msvcp140_1.dll" set "VCREDIST_OK=1"
)
if not "!VCREDIST_OK!"=="1" (
    echo   Installing/updating Microsoft Visual C++ x64 Runtime...
    set "VC_EXE=%TEMP%\vc_redist.x64.exe"
    call :download_file "https://aka.ms/vs/17/release/vc_redist.x64.exe" "!VC_EXE!"
    if exist "!VC_EXE!" (
        start /wait "" "!VC_EXE!" /install /passive /norestart
        del /f /q "!VC_EXE!" >nul 2>&1
    )
)

call :find_python
if not defined PYTHON_EXE (
    echo   Python 3.10+ not found. Downloading and installing Python 3.12.8...
    where winget >nul 2>&1
    if not errorlevel 1 (
        winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        call :refresh_path
        call :find_python
    )
)
if not defined PYTHON_EXE (
    set "PY_INST=%TEMP%\python-3.12.8-amd64.exe"
    call :download_file "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe" "!PY_INST!"
    if not exist "!PY_INST!" (
        echo   [ERROR] Failed to download Python 3.12.8 installer.
        goto :fail
    )
    start /wait "" "!PY_INST!" /passive InstallAllUsers=0 PrependPath=1 Include_test=0 Include_pip=1
    del /f /q "!PY_INST!" >nul 2>&1
    call :refresh_path
    call :find_python
)
if not defined PYTHON_EXE (
    echo   [ERROR] Python 3.10+ is required and could not be found after installation.
    goto :fail
)
for /f "delims=" %%V in ('"!PYTHON_EXE!" --version 2^>^&1') do echo   [OK] Using %%V ^(!PYTHON_EXE!^)
echo.

:: ------------------------------------------------------------------
:: 2. Download FFmpeg & FFprobe into bin\
:: ------------------------------------------------------------------
echo [2/4] Checking local FFmpeg binaries in bin\...
if not exist "%BIN_DIR%" mkdir "%BIN_DIR%"
if exist "%FFMPEG_EXE%" if exist "%FFPROBE_EXE%" (
    echo   [OK] ffmpeg.exe and ffprobe.exe already exist in bin\.
    goto :setup_venv
)

set "FF_ZIP=%TEMP%\sv_ffmpeg_%RANDOM%.zip"
set "FF_TMP=%TEMP%\sv_ffmpeg_extract_%RANDOM%"
echo   Downloading FFmpeg ^(win64 GPL build^)...
call :download_file "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" "!FF_ZIP!"
if not exist "!FF_ZIP!" (
    echo   Primary mirror failed, trying fallback mirror...
    call :download_file "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" "!FF_ZIP!"
)
if not exist "!FF_ZIP!" (
    echo   [ERROR] Could not download FFmpeg archive.
    goto :fail
)

echo   Extracting ffmpeg.exe and ffprobe.exe to bin\...
if exist "!FF_TMP!" rmdir /s /q "!FF_TMP!"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '!FF_ZIP!' -DestinationPath '!FF_TMP!' -Force"
if errorlevel 1 (
    echo   [ERROR] Failed to extract FFmpeg archive.
    goto :fail
)

for /r "!FF_TMP!" %%F in (ffmpeg.exe ffprobe.exe) do (
    if /i "%%~nxF"=="ffmpeg.exe" copy /y "%%F" "%FFMPEG_EXE%" >nul
    if /i "%%~nxF"=="ffprobe.exe" copy /y "%%F" "%FFPROBE_EXE%" >nul
)
del /f /q "!FF_ZIP!" >nul 2>&1
rmdir /s /q "!FF_TMP!" >nul 2>&1

if not exist "%FFMPEG_EXE%" (
    echo   [ERROR] ffmpeg.exe was not found inside the downloaded archive.
    goto :fail
)
if not exist "%FFPROBE_EXE%" (
    echo   [ERROR] ffprobe.exe was not found inside the downloaded archive.
    goto :fail
)
echo   [OK] Installed ffmpeg.exe and ffprobe.exe into bin\.

:setup_venv
echo.
:: ------------------------------------------------------------------
:: 3. Create local .venv and install Python dependencies
:: ------------------------------------------------------------------
echo [3/4] Setting up local Python environment and dependencies...
if not exist "%VENV_DIR%\Scripts\python.exe" (
    echo   Creating virtual environment in .venv\...
    "!PYTHON_EXE!" -m venv "%VENV_DIR%"
    if errorlevel 1 goto :fail
)
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

"%VENV_PY%" -m pip --version >nul 2>&1
if errorlevel 1 (
    "%VENV_PY%" -m ensurepip --upgrade
    if errorlevel 1 goto :fail
)

"%VENV_PY%" -m pip install --upgrade pip
if exist "%~dp0requirements.txt" (
    "%VENV_PY%" -m pip install --upgrade -r "%~dp0requirements.txt"
) else (
    "%VENV_PY%" -m pip install --upgrade PySide6 yt-dlp requests mutagen pillow
)
if errorlevel 1 goto :fail
echo   [OK] All Python dependencies are ready.
echo.

:: ------------------------------------------------------------------
:: 4. Launch local app.py (not compiled .exe)
:: ------------------------------------------------------------------
echo [4/4] Launching StreamVault ^(python app.py^)...
"%VENV_PY%" "%~dp0app.py"
if errorlevel 1 goto :fail
exit /b 0

:: ------------------------------------------------------------------
:: Subroutines
:: ------------------------------------------------------------------
:find_python
set "PYTHON_EXE="
for %%C in (python python3) do (
    for /f "delims=" %%P in ('where %%C 2^>nul') do (
        "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "PYTHON_EXE=%%P"
            exit /b 0
        )
    )
)
where py >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do (
        "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "PYTHON_EXE=%%P"
            exit /b 0
        )
    )
)
for /d %%D in ("%LocalAppData%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "PYTHON_EXE=%%D\python.exe"
            exit /b 0
        )
    )
)
exit /b 1

:refresh_path
for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v Path 2^>nul') do set "USER_PATH=%%B"
for /f "tokens=2*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v Path 2^>nul') do set "SYS_PATH=%%B"
set "PATH=%SYS_PATH%;%USER_PATH%;%PATH%"
exit /b 0

:download_file
set "_DL_URL=%~1"
set "_DL_OUT=%~2"
where curl.exe >nul 2>&1
if not errorlevel 1 (
    curl.exe -L --fail --retry 3 --output "%_DL_OUT%" "%_DL_URL%"
    if not errorlevel 1 if exist "%_DL_OUT%" exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%_DL_URL%' -OutFile '%_DL_OUT%' -UseBasicParsing"
exit /b %errorlevel%

:fail
echo.
echo Failed to set up or launch StreamVault locally.
pause
exit /b 1
