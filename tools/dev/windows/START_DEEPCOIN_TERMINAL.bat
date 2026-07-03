@echo off
set "ROOT=%~dp0"
powershell.exe -NoExit -ExecutionPolicy Bypass -File "%ROOT%START_DEEPCOIN_TERMINAL.ps1" -KillStale
