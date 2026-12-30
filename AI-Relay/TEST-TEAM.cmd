@echo off
setlocal
echo AI Relay - account A (Team) only, Gemini + Claude usage comparison.
echo If the team passes, run each solo baseline once. Uses both subscriptions.
py -3 -B "%~dp0team\measure.py" --login --compare
set "rc=%errorlevel%"
echo.
echo both_lower = both used fewer observed tokens. not_both_lower = at least one did not.
echo inconclusive = no valid comparison. Token counts do not measure remaining plan quota.
pause
exit /b %rc%
