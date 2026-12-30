@echo off
setlocal
py -3 -I -B "%~dp0team\usage_log.py"
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
