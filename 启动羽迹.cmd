@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0tools\start_lite.ps1"
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
