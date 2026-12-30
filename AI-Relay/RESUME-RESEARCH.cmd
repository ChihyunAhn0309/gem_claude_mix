@echo off
setlocal
py -3 -I -B "%~dp0team\launch.py" --interactive --resume-thread
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
