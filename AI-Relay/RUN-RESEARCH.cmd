@echo off
setlocal
py -3 -I -B "%~dp0team\launch.py" --menu
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
