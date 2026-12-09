@echo off
title YTGrab - update the download engine
cd /d "%~dp0"
echo(
echo   YTGrab updates yt-dlp and gallery-dl by itself (Settings - Updates).
echo   This does the same by hand - run it whenever downloads start failing.
echo(
echo   Quit YTGrab from its tray icon first, so nothing is in use.
echo(
pause
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install --upgrade --upgrade-strategy only-if-needed "yt-dlp[default,curl-cffi]" gallery-dl
echo(
pause
