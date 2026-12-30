@echo off
setlocal
echo L5 dual panel. Public or synthetic work only.
echo Uses Gemini lead, two Opus workers and a second Gemini verification.
py -3 -B "%~dp0team\launch.py" 5 --accounts dual --panel --interactive
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
