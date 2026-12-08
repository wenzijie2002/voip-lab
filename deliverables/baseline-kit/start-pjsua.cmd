@echo off
rem ============================================================
rem  pjsua 相对路径启动脚本
rem  用 %~dp0 取脚本自身所在目录，因此整个文件夹可以任意移动、
rem  换盘符、改目录名，脚本都不需要修改。
rem ============================================================
setlocal

set "PJSUA=%~dp0pjsua-x86_64-x64-vc14-Release.exe"

if not exist "%PJSUA%" (
    echo [错误] 同目录下找不到 pjsua-x86_64-x64-vc14-Release.exe
    echo        当前目录：%~dp0
    exit /b 1
)

rem 默认参数：只走 UDP、锁回环地址、最多一路通话。
rem 追加的参数会覆盖同名默认值，例如：
rem   start-pjsua.cmd --local-port=15061 --rtp-port=14010
"%PJSUA%" --no-tcp --ip-addr=127.0.0.1 --bound-addr=127.0.0.1 --max-calls=1 %*

set "CODE=%ERRORLEVEL%"
endlocal & exit /b %CODE%
