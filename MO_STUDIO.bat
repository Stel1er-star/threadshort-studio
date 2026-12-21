@echo off
chcp 65001 >nul
setlocal
title ThreadShort Studio - Web Server
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [!] Chua thay moi truong Python .venv. Dang tu dong chay bo cai lan dau...
    call "%~dp0CAI_DAT_LAN_DAU.bat" --no-pause
    if not exist "%~dp0.venv\Scripts\python.exe" (
        echo [LOI] Cai dat chua thanh cong. Vui long xem huong dan trong HUONG_DAN_SU_DUNG.txt
        pause
        exit /b 1
    )
)

echo ========================================================
echo   Dang khoi dong ThreadShort Studio...
echo   (Giu cua so nay mo trong luc dung tool)
echo ========================================================
"%~dp0.venv\Scripts\python.exe" "%~dp0run.py" --open
pause
