@echo off
setlocal
set "PJSUA=%~dp0pjproject-2.18\pjsip-apps\bin\pjsua-x86_64-x64-vc14-Release.exe"
if not exist "%PJSUA%" (
    echo PJSUA binary could not be found.
    exit /b 1
)
"%PJSUA%" --no-tcp --max-calls=1 %*
exit /b %ERRORLEVEL%
