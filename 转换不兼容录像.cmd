@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -ExecutionPolicy RemoteSigned -File "%~dp0tools\lite_preview.ps1"
set "rc=%errorlevel%"
if not "%rc%"=="2" pause
exit /b %rc%
