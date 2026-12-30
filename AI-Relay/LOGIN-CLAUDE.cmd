@echo off
setlocal
echo Claude Code sign-in only. No model requests.
choice /C AB /M "Choose A for Team, B for personal (Pro)"
if errorlevel 3 exit /b 2
if not errorlevel 1 exit /b 2
if errorlevel 2 (
    py -3 -I -B "%~dp0team\bridge.py" login B
) else (
    py -3 -I -B "%~dp0team\bridge.py" login A
)
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
