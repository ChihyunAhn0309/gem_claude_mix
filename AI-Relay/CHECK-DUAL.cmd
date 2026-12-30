@echo off
setlocal
echo AI Relay - Live synthetic L2 test. No project files are needed.
echo Uses one Gemini request and one Claude Code worker on each of two accounts.
choice /C YN /N /M "Run this test and use subscription allowance? [Y/N] "
if not "%errorlevel%"=="1" exit /b 0
py -3 -I -B "%~dp0team\dual_test.py" --live
set "rc=%errorlevel%"
echo.
echo Token counts are observed usage only. This test does not measure remaining quota.
pause
exit /b %rc%
