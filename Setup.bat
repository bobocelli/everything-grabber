@echo off
setlocal enabledelayedexpansion
title YTGrab setup
cd /d "%~dp0"

echo(
echo   ==============================
echo    YTGrab  -  first-time setup
echo   ==============================
echo(

set "PY="
py -3 --version >nul 2>&1
if %errorlevel%==0 set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1
    if !errorlevel!==0 set "PY=python"
)
if not defined PY goto NOPYTHON

echo   [1/3] Creating a private Python environment...
%PY% -m venv .venv
if errorlevel 1 goto FAIL

echo   [2/3] Installing yt-dlp and the interface (takes a minute)...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install --upgrade "yt-dlp[default,curl-cffi]" gallery-dl PySide6-Essentials
if errorlevel 1 goto FAIL

echo   [3/3] Creating a Desktop shortcut...
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\YTGrab.lnk'); $s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='\"%~dp0ytgrab.pyw\"'; $s.WorkingDirectory='%~dp0'; $s.Save()" >nul 2>&1

echo(
echo   Done. Starting YTGrab...
start "" ".venv\Scripts\pythonw.exe" "ytgrab.pyw"
timeout /t 2 >nul
exit /b 0

:NOPYTHON
echo   Python was not found on this PC.
echo   Trying to install it with winget...
echo(
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
echo(
echo   If that worked: close this window and run Setup.bat again.
echo   If winget is missing, get Python from https://python.org/downloads
echo   (tick "Add python.exe to PATH" in the installer).
echo(
pause
exit /b 1

:FAIL
echo(
echo   Something went wrong above. Copy the red text and send it over.
echo(
pause
exit /b 1
