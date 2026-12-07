@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
if "%~1"=="" (
  echo Drag a folder with music files and a photo onto run.bat
  pause
  exit /b
)
%PY% make_video.py "%~1"
pause
