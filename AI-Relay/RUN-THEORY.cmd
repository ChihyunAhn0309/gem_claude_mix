@echo off
setlocal
py -3 -I -B "%~dp0team\launch.py" --interactive --theory
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
