@echo off
chcp 65001 >nul
setlocal
title Cai Dat Lan Dau - ThreadShort Studio
cd /d "%~dp0"

echo ========================================================
echo    CAI DAT TU DONG THREADSHORT STUDIO (CHI 1 LAN)
echo ========================================================
echo.

REM Kiem tra da giai nen ZIP chua
if not exist "%~dp0app\main.py" goto :err_not_extracted

REM ========================================================
REM 1. TIM PYTHON 3 (UU TIEN 3.11 / 3.12, BO QUA STORE STUB)
REM ========================================================
set "PY_EXE="
set "PY_ARGS="
call :find_python
if defined PY_EXE goto :python_ready

echo [!] May chua co Python 3.10+. Dang tu dong cai Python 3.11 qua Winget...
where winget >nul 2>&1
if errorlevel 1 goto :err_no_python

winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
echo.
echo [*] Dang tim lai Python 3.11 vua cai...
call :find_python
if defined PY_EXE goto :python_ready

echo [!] Da cai Python xong nhung Windows can lam moi bien moi truong.
echo     Vui long DONG cua so nay va bam dup lai file CAI_DAT_LAN_DAU.bat!
goto :end_fail

:python_ready
echo [1/4] Da tim thay Python:
"%PY_EXE%" %PY_ARGS% --version
echo.

REM ========================================================
REM 2. KIEM TRA VA TU DONG CAI FFMPEG
REM ========================================================
set "HAS_FFMPEG=0"
if exist "%~dp0bin\ffmpeg.exe" set "HAS_FFMPEG=1"
if "%HAS_FFMPEG%"=="0" call :check_ffmpeg_path
if "%HAS_FFMPEG%"=="0" if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" set "HAS_FFMPEG=1"
if "%HAS_FFMPEG%"=="0" call :check_ffmpeg_winget

if "%HAS_FFMPEG%"=="1" (
    echo [2/4] FFmpeg da san sang!
    goto :step_venv
)

echo [2/4] May chua co FFmpeg. Dang tu dong cai FFmpeg qua Winget...
where winget >nul 2>&1
if errorlevel 1 goto :warn_no_winget_ffmpeg
winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
echo.
goto :step_venv

:warn_no_winget_ffmpeg
echo [CANH BAO] Khong thay winget. Hay cai FFmpeg va them vao PATH hoac chep ffmpeg.exe + ffprobe.exe vao thu muc bin\
goto :step_venv

:step_venv
REM ========================================================
REM 3. TAO MOI TRUONG AO .venv VA CAI THU VIEN PYTHON
REM ========================================================
echo.
echo [3/4] Dang tao moi truong .venv va cai thu vien Python - cho 1-2 phut...
if exist "%~dp0.venv\Scripts\python.exe" goto :venv_ready

"%PY_EXE%" %PY_ARGS% -m venv "%~dp0.venv"
if errorlevel 1 goto :err_venv

:venv_ready
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip --disable-pip-version-check

echo.
echo [*] Dang cai cac thu vien loi bat buoc...
"%~dp0.venv\Scripts\pip.exe" install --disable-pip-version-check fastapi "uvicorn[standard]" playwright edge-tts pydantic python-multipart httpx Pillow numpy python-dotenv jinja2 yt-dlp
if errorlevel 1 goto :err_pip_core

echo.
echo [*] Dang cai giong doc CapCut Neural TTS...
"%~dp0.venv\Scripts\pip.exe" install --disable-pip-version-check "capcut-tts-api @ https://github.com/K07VN/capcut-tts-api/archive/refs/heads/main.zip"
if errorlevel 1 echo [LUU Y] Khong tai duoc capcut-tts-api tu GitHub - tool van chay binh thuong voi Edge-TTS.

echo.
echo [*] Dang cai mo-dun bo tro OCR doc anh va VieNeu-TTS...
"%~dp0.venv\Scripts\pip.exe" install --disable-pip-version-check onnxruntime rapidocr
if errorlevel 1 echo [LUU Y] Bo qua OCR offline - khong anh huong tinh nang dung video chinh.

"%~dp0.venv\Scripts\pip.exe" install --disable-pip-version-check "tokenizers>=0.20,<1.0" vieneu
if errorlevel 1 echo [LUU Y] Bo qua VieNeu-TTS - giong CapCut va Edge-TTS van hoat dong day du.

REM ========================================================
REM 4. KIEM TRA TRINH DUYET CHROME / EDGE CHO PLAYWRIGHT
REM ========================================================
echo.
echo [4/4] Kiem tra trinh duyet Chrome / Edge...
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" goto :found_chrome
if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" goto :found_chrome
if exist "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" goto :found_edge
if exist "C:\Program Files\Microsoft\Edge\Application\msedge.exe" goto :found_edge

echo      -^> Khong thay Chrome/Edge, dang tai Chromium cho Playwright...
"%~dp0.venv\Scripts\python.exe" -m playwright install chromium
goto :install_done

:found_chrome
echo      -^> Da thay Google Chrome. Khong can tai them Chromium!
goto :install_done

:found_edge
echo      -^> Da thay Microsoft Edge. Khong can tai them Chromium!
goto :install_done

:install_done
echo.
echo ========================================================
echo   CAI DAT HOAN TAT 100%%!
echo   Tu gio chi can bam dup file: MO_STUDIO.bat de su dung.
echo ========================================================
if /i not "%~1"=="--no-pause" pause
exit /b 0

:err_not_extracted
echo [LOI] Ban dang chay truc tiep ben trong file ZIP hoac thieu thu muc app\!
echo       Hay bam chuot phai vao file ZIP -^> chon "Extract All" -^> giai nen ra thu muc rieng
echo       VD: D:\ThreadShort_Studio roi chay lai CAI_DAT_LAN_DAU.bat!
goto :end_fail

:err_no_python
echo [LOI] May chua co Python 3.11 va khong tim thay winget.
echo       Vui long tai va cai Python 3.11 tai: https://www.python.org/downloads/
echo       Luu y: Nho tich chon "Add python.exe to PATH" khi cai!
goto :end_fail

:err_venv
echo [LOI] Khong tao duoc moi truong ao .venv!
goto :end_fail

:err_pip_core
echo [LOI] Cai thu vien loi that bai. Hay kiem tra ket noi mang roi chay lai!
goto :end_fail

:end_fail
echo.
if /i not "%~1"=="--no-pause" pause
exit /b 1

REM ========================================================
REM CAC HAM HO TRO (KHONG DUNG DAU NGOAC TRONG KHOI IF/FOR)
REM ========================================================
:check_ffmpeg_path
where ffmpeg >nul 2>&1
if not errorlevel 1 set "HAS_FFMPEG=1"
exit /b 0

:check_ffmpeg_winget
for /f "delims=" %%F in ('dir /b /s "%LOCALAPPDATA%\Microsoft\WinGet\Packages\ffmpeg.exe" 2^>nul') do set "HAS_FFMPEG=1"
exit /b 0

:find_python
call :try_py -3.11
if defined PY_EXE exit /b 0
call :try_py -3.12
if defined PY_EXE exit /b 0
call :try_py -3.10
if defined PY_EXE exit /b 0

call :try_exe "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if defined PY_EXE exit /b 0
call :try_exe "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY_EXE exit /b 0
call :try_exe "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
if defined PY_EXE exit /b 0
call :try_exe "C:\Program Files\Python311\python.exe"
if defined PY_EXE exit /b 0
call :try_exe "C:\Program Files\Python312\python.exe"
if defined PY_EXE exit /b 0
call :try_exe "C:\Python311\python.exe"
if defined PY_EXE exit /b 0
call :try_exe "C:\Python312\python.exe"
if defined PY_EXE exit /b 0

call :try_py -3
if defined PY_EXE exit /b 0
call :try_exe python
if defined PY_EXE exit /b 0
exit /b 1

:try_py
py %~1 -c "import sys; assert sys.version_info.major==3 and sys.version_info.minor>=10" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARGS=%~1"
)
exit /b 0

:try_exe
"%~1" -c "import sys; assert sys.version_info.major==3 and sys.version_info.minor>=10" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=%~1"
    set "PY_ARGS="
)
exit /b 0
