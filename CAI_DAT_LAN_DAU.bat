@echo off
chcp 65001 >nul
setlocal
title Cai Dat Lan Dau - ThreadShort Studio
cd /d "%~dp0"

echo ========================================================
echo    CAI DAT TU DONG THREADSHORT STUDIO (CHI 1 LAN)
echo ========================================================
echo.

REM 1. Tim Python 3
set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 --version >nul 2>&1
    if %errorlevel%==0 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if %errorlevel%==0 (
        python --version >nul 2>&1
        if %errorlevel%==0 set "PY_CMD=python"
    )
)

if not defined PY_CMD (
    echo [!] May chua co Python 3. Dang thu cai Python 3.11 qua Winget...
    where winget >nul 2>&1
    if %errorlevel%==0 (
        winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
        echo.
        echo [!] Da cai Python. Vui long DONG cua so nay va mo lai CAI_DAT_LAN_DAU.bat!
    ) else (
        echo [LOI] Vui long tai va cai Python 3.11 tai: https://www.python.org/downloads/
        echo       (Nho tich chon "Add python.exe to PATH" khi cai!)
    )
    if /i not "%~1"=="--no-pause" pause
    exit /b 1
)

echo [1/4] Da tim thay Python:
%PY_CMD% --version

REM 2. Kiem tra FFmpeg
set "HAS_FFMPEG=0"
if exist "%~dp0bin\ffmpeg.exe" set "HAS_FFMPEG=1"
where ffmpeg >nul 2>&1
if %errorlevel%==0 set "HAS_FFMPEG=1"
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" set "HAS_FFMPEG=1"

if "%HAS_FFMPEG%"=="0" (
    echo.
    echo [2/4] May chua co FFmpeg. Dang tu dong cai FFmpeg qua Winget...
    where winget >nul 2>&1
    if %errorlevel%==0 (
        winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
    ) else (
        echo [CANH BAO] Khong tim thay winget. Hay cai FFmpeg va them vao PATH hoac chep ffmpeg.exe + ffprobe.exe vao thu muc bin\
    )
) else (
    echo [2/4] FFmpeg da san sang!
)

REM 3. Tao moi truong ao .venv & cai thu vien
echo.
echo [3/4] Dang tao moi truong .venv va cai thu vien Python (cho 1-2 phut)...
if not exist "%~dp0.venv\Scripts\python.exe" (
    %PY_CMD% -m venv "%~dp0.venv"
)
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0.venv\Scripts\pip.exe" install -r "%~dp0requirements.txt"
if %errorlevel% neq 0 (
    echo [LOI] Cai thu vien that bai. Kiem tra ket noi mang roi chay lai!
    if /i not "%~1"=="--no-pause" pause
    exit /b 1
)

REM 4. Kiem tra trinh duyet Chrome / Edge cho Playwright
echo.
echo [4/4] Kiem tra trinh duyet (Chrome / Edge)...
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" (
    echo      -> Da thay Google Chrome. Khong can tai them Chromium!
) else if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" (
    echo      -> Da thay Google Chrome. Khong can tai them Chromium!
) else if exist "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" (
    echo      -> Da thay Microsoft Edge. Khong can tai them Chromium!
) else (
    echo      -> Khong thay Chrome/Edge, dang tai Chromium cho Playwright...
    "%~dp0.venv\Scripts\python.exe" -m playwright install chromium
)

echo.
echo ========================================================
echo   CAI DAT HOAN TAT 100%%!
echo   Tu gio chi can bam dup file: MO_STUDIO.bat de su dung.
echo ========================================================
if /i not "%~1"=="--no-pause" pause
