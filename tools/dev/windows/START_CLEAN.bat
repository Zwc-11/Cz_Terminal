@echo off
echo ============================================
echo CLEAN START - QUANT TERMINAL
echo ============================================
echo.

set "ROOT=%~dp0\..\..\.."


echo [1/2] Starting Frontend...
cd /d "%ROOT%\frontend"
start "Frontend" cmd /k "npm run dev"
timeout /t 3 >nul

echo.
echo [2/2] System Ready!
echo ============================================
echo.
echo Frontend: http://localhost:5173
echo.
echo ============================================
pause
