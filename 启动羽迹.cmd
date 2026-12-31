@echo off
setlocal DisableDelayedExpansion
set "rlBuildOnly="
if /i "%~1"=="-BuildOnly" set "rlBuildOnly=-BuildOnly"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0tools\start_live.ps1" %rlBuildOnly%
set "rc=%errorlevel%"
if not "%rc%"=="0" if not defined rlBuildOnly pause
exit /b %rc%
