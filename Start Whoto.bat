@echo off
rem Double-click to start Whoto. Your browser opens when it's ready.
rem Close this window (or press Ctrl+C in it) to stop Whoto. Works from wherever this folder is.
title Whoto
set PYTHONUTF8=1
set "WHOTO_PY=%USERPROFILE%\miniconda3\envs\whoto\python.exe"
if not exist "%WHOTO_PY%" (
  echo Can't find the Python setup for Whoto: %WHOTO_PY%
  echo Make it once with:  conda create -n whoto python=3.12  then  pip install -r requirements.txt
  pause
  exit /b 1
)
cd /d "%~dp0"
echo Starting Whoto ... your browser opens in a moment.
echo Keep this window open while you use Whoto; close it to stop.
echo.
"%WHOTO_PY%" -m whoto serve
echo.
echo Whoto has stopped.
pause
