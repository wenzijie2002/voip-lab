@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY="
if defined VOIP_PYTHON_HOME set "PY=%VOIP_PYTHON_HOME%\python.exe"
for %%V in (315 314 313) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
  if not defined PY if exist "%ProgramFiles%\Python%%V\python.exe" set "PY=%ProgramFiles%\Python%%V\python.exe"
)
if not defined PY (
  echo Install Windows x64 CPython 3.13-3.15 or set VOIP_PYTHON_HOME.
  if not defined VOIP_NO_PAUSE pause
  exit /b 1
)
"%PY%" -B -u -X utf8 deliverables\unified\bootstrap.py %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo Build failed. Check the first error above.
if not defined VOIP_NO_PAUSE pause
exit /b %RC%
