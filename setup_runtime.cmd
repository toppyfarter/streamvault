@echo off
setlocal EnableExtensions EnableDelayedExpansion

title StreamVault — Runtime & Python Setup
cd /d "%~dp0"

echo ==============================================================
echo   StreamVault — Python ^& Required Runtimes Checker
echo ==============================================================
echo.

:: ------------------------------------------------------------------
:: 1. Check Microsoft Visual C++ 2015-2022 Redistributable (x64)
:: ------------------------------------------------------------------
echo [1/3] Checking Microsoft Visual C++ Redistributable (x64)...
set "VCREDIST_OK=0"
reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" /v Installed 2>nul | find "0x1" >nul
if not errorlevel 1 (
    if exist "%SystemRoot%\System32\vcruntime140.dll" if exist "%SystemRoot%\System32\vcruntime140_1.dll" if exist "%SystemRoot%\System32\msvcp140_1.dll" set "VCREDIST_OK=1"
)

if "!VCREDIST_OK!"=="1" (
    echo   [OK] Visual C++ x64 Runtime is already installed.
) else (
    echo   [MISSING] Downloading Microsoft Visual C++ x64 Runtime...
    set "VC_URL=https://aka.ms/vs/17/release/vc_redist.x64.exe"
    set "VC_EXE=%TEMP%\vc_redist.x64.exe"
    call :download_file "!VC_URL!" "!VC_EXE!"
    if not exist "!VC_EXE!" (
        echo   [ERROR] Failed to download Visual C++ Redistributable.
        goto :fail
    )
    echo   Installing Visual C++ x64 Runtime...
    start /wait "" "!VC_EXE!" /install /passive /norestart
    del /f /q "!VC_EXE!" >nul 2>&1
    echo   [OK] Visual C++ x64 Runtime installed.
)
echo.

:: ------------------------------------------------------------------
:: 2. Check Python 3.10+
:: ------------------------------------------------------------------
echo [2/3] Checking Python 3.10+...
call :find_python
if defined PYTHON_EXE (
    for /f "delims=" %%V in ('"!PYTHON_EXE!" --version 2^>^&1') do echo   [OK] Found %%V ^(!PYTHON_EXE!^)
) else (
    echo   [MISSING] Python 3.10+ not found. Installing Python 3.12...
    where winget >nul 2>&1
    if not errorlevel 1 (
        echo   Attempting install via winget...
        winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        call :refresh_path
        call :find_python
    )
    if not defined PYTHON_EXE (
        set "PY_URL=https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
        set "PY_INST=%TEMP%\python-3.12.8-amd64.exe"
        echo   Downloading Python 3.12.8 installer from python.org...
        call :download_file "!PY_URL!" "!PY_INST!"
        if not exist "!PY_INST!" (
            echo   [ERROR] Failed to download Python installer.
            goto :fail
        )
        echo   Installing Python 3.12.8 ^(PrependPath=1, Include_pip=1^)...
        start /wait "" "!PY_INST!" /passive InstallAllUsers=0 PrependPath=1 Include_test=0 Include_pip=1
        del /f /q "!PY_INST!" >nul 2>&1
        call :refresh_path
        call :find_python
    )
    if not defined PYTHON_EXE (
        echo   [ERROR] Python installation could not be verified. Please restart your terminal and try again.
        goto :fail
    )
    for /f "delims=" %%V in ('"!PYTHON_EXE!" --version 2^>^&1') do echo   [OK] Installed %%V ^(!PYTHON_EXE!^)
)
echo.

:: ------------------------------------------------------------------
:: 3. Verify pip & install required Python runtime packages
:: ------------------------------------------------------------------
echo [3/3] Checking pip and required Python packages...
"!PYTHON_EXE!" -m pip --version >nul 2>&1
if errorlevel 1 (
    echo   Bootstrapping pip...
    "!PYTHON_EXE!" -m ensurepip --upgrade
    if errorlevel 1 goto :fail
)

"!PYTHON_EXE!" -m pip install --upgrade pip
if exist "%~dp0requirements.txt" (
    "!PYTHON_EXE!" -m pip install --upgrade -r "%~dp0requirements.txt"
    if errorlevel 1 goto :fail
) else (
    "!PYTHON_EXE!" -m pip install --upgrade PySide6 yt-dlp requests mutagen pillow
    if errorlevel 1 goto :fail
)

echo.
echo ==============================================================
echo   All Python and runtime requirements are ready!
echo   - To build StreamVault.exe:  python build.py
echo   - To run local Python app:   setup_local.cmd
echo ==============================================================
echo.
pause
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
echo Setup failed. Please check your internet connection or run as Administrator if needed.
pause
exit /b 1
