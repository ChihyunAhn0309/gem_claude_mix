@echo off
setlocal
py -3 -B "%~dp0team\local_ops.py" --usage
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
