@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
if "%~1"=="" (
  echo Drag a folder with the song, photos and lyric timing file onto run_lyrics.bat
  pause
  exit /b
)
%PY% make_lyric_video.py "%~1"
pause
