$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Error "Virtualenv not found in $venvPy. Hay chay CAI_DAT_LAN_DAU.bat truoc!"
}
Write-Host "Starting ThreadShort Studio..." -ForegroundColor Cyan
& $venvPy (Join-Path $PSScriptRoot "run.py") --open
