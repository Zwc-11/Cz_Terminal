@echo off
set "ROOT=%~dp0\..\..\.."
cd /d "%ROOT%"
python -m pip install -e backend\py[dev]
