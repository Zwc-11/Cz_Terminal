@echo off
set "ROOT=%~dp0\..\..\.."
cd /d "%ROOT%"
python -m pytest backend\py\tests
pause
