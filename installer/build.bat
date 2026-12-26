@echo off
rem Makes dist\WhotoSetup.exe on this computer (GitHub does the same: see .github\workflows\installer.yml).
rem Needs Inno Setup once:  winget install JRSoftware.InnoSetup
setlocal
title Building the Whoto installer
set PYTHONUTF8=1
cd /d "%~dp0.."

set "ISCC="
for %%D in ("%ProgramFiles(x86)%\Inno Setup 6" "%ProgramFiles%\Inno Setup 6" "%LOCALAPPDATA%\Programs\Inno Setup 6") do if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
if not defined ISCC (
  echo Inno Setup isn't installed. Run this once, then try again:
  echo   winget install JRSoftware.InnoSetup
  goto :failed
)

rem its own Python environment, so the one you run Whoto with stays as it is
set "VPY=build\venv\Scripts\python.exe"
if not exist "%VPY%" (
  echo Making a Python environment for building ...
  py -3.12 -m venv build\venv 2>nul || "%USERPROFILE%\miniconda3\envs\whoto\python.exe" -m venv build\venv
)
if not exist "%VPY%" (
  echo Python 3.12 is needed:  winget install Python.Python.3.12
  goto :failed
)
echo Installing the packages ...
"%VPY%" -m pip install -q -r installer\requirements.txt || goto :failed
for /f %%V in ('call "%VPY%" -c "from whoto.common import VERSION; print(VERSION)"') do set "VERSION=%%V"
if not defined VERSION goto :failed

rem only Windows and its own Python from here on: PyInstaller also packs what it finds in other programs' folders, like an OpenSSL (from Git)
rem that doesn't work with this Python, and 500 MB of NVIDIA's files
set "PATH=%SystemRoot%\System32;%SystemRoot%"
for /f "delims=" %%B in ('call "%VPY%" -c "import sys; print(sys.base_prefix)"') do if exist "%%B\Library\bin" set "PATH=%%B\Library\bin;%PATH%"

echo Packing Whoto %VERSION% ...
"%VPY%" installer\licences.py build\licences.txt || goto :failed
"%VPY%" -m PyInstaller --noconfirm --log-level WARN --workpath build\work installer\whoto.spec || goto :failed

echo Checking that nothing is missing ...
start "" /wait dist\Whoto\Whoto.exe --self-test build\selftest.json
if errorlevel 1 (
  type build\selftest.json
  goto :failed
)

echo Making the setup file (a few minutes) ...
"%ISCC%" /Q "/DVersion=%VERSION%" installer\whoto.iss || goto :failed
echo.
echo Done: %CD%\dist\WhotoSetup.exe
explorer /select,"%CD%\dist\WhotoSetup.exe"
pause
exit /b 0

:failed
echo.
echo The installer wasn't made.
pause
exit /b 1
