@echo off
rem Build guiua-video.exe by default, or guiua.exe with --audio. build.py locates
rem the MSVC compiler and Windows SDK by itself (no vcvars64.bat needed).
setlocal
set HERE=%~dp0

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] python not found in PATH.
  echo         Install Python 3, then run:  python "%HERE%build.py"
  exit /b 1
)

python "%HERE%build.py" %*
if errorlevel 1 (
  echo.
  echo [FAILED] build failed, see messages above.
  exit /b 1
)
