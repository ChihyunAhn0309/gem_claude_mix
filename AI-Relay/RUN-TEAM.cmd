@echo off
setlocal
py -3 -B "%~dp0team\launch.py" --interactive
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
