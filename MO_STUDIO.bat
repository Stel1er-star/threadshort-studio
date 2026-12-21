@echo off
chcp 65001 >nul
setlocal
title ThreadShort Studio - Web Server
cd /d "%~dp0"

if not exist "%~dp0app\main.py" (
    echo [LOI] Ban dang mo truc tiep ben trong file ZIP!
    echo       Hay giai nen file ZIP ra mot thu muc rieng truoc khi chay MO_STUDIO.bat.
    pause
    exit /b 1
)

if exist "%~dp0.venv\Scripts\python.exe" goto :run_studio

echo [!] Chua thay moi truong Python .venv. Dang tu dong chay bo cai lan dau...
call "%~dp0CAI_DAT_LAN_DAU.bat" --no-pause
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [LOI] Cai dat chua thanh cong. Vui long xem huong dan trong HUONG_DAN_SU_DUNG.txt
    pause
    exit /b 1
)

:run_studio
echo ========================================================
echo   Dang khoi dong ThreadShort Studio...
echo   Giu cua so nay mo trong luc dung tool
echo ========================================================
"%~dp0.venv\Scripts\python.exe" "%~dp0run.py" --open
pause
