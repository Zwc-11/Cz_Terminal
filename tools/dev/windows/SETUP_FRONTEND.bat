@echo off
REM Setup React Frontend for the personal quant terminal
REM Run this file directly in Windows Explorer (double-click)

set "ROOT=%~dp0\..\..\.."
cd /d "%ROOT%"

echo ========================================
echo   REACT FRONTEND SETUP
echo ========================================
echo.

if not exist "%ROOT%\frontend\package.json" (
    echo Creating React project with Vite...
    echo.
    call npm create vite@latest "%ROOT%\frontend" -- --template react
    if errorlevel 1 (
        echo.
        echo ERROR: npm command failed!
        echo Please run this in PowerShell instead:
        echo   cd %ROOT%
        echo   npm create vite@latest "%ROOT%\frontend" -- --template react
        pause
        exit /b 1
    )
)

echo.
echo Installing dependencies...
cd /d "%ROOT%\frontend"
call npm install

echo.
echo ========================================
echo   SUCCESS! Frontend Setup Complete
echo ========================================
echo.
echo Next steps:
echo   1. cd %ROOT%\frontend
echo   2. npm run dev
echo.
echo Then open: http://localhost:5173
echo.
pause
