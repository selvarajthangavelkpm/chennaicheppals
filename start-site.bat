@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "CHEPPALS_PORT=%~1"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-site.ps1"
set "SITE_EXIT=%ERRORLEVEL%"
popd
if not "%SITE_EXIT%"=="0" (
    echo.
    pause
)
exit /b %SITE_EXIT%
