@echo off
setlocal DisableDelayedExpansion
where py.exe >nul 2>&1
if errorlevel 1 (
    python -I -B "%~dp0setup.py" --apply --install-cli --login %*
) else (
    py -3 -I -B "%~dp0setup.py" --apply --install-cli --login %*
)
set "rc=%errorlevel%"
echo.
if not "%rc%"=="0" echo Installation incomplete. See README.md for prerequisites and account checks.
pause
exit /b %rc%
