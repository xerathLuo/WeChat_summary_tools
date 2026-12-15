@echo off
REM ============================================================
REM  WeChat Group Chat Summary Assistant - launcher
REM  Default: launches cleanly via pythonw.exe (no console window).
REM  Debug:   run.bat --console  (keeps console open for logs)
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0"
setlocal EnableExtensions

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found.
    echo         Please run install.bat first.
    echo.
    pause
    exit /b 1
)

if /I "%~1"=="--console" goto :console_mode
if /I "%~1"=="--debug" goto :console_mode

if exist ".venv\Scripts\pythonw.exe" (
    start "" /D "%~dp0" ".venv\Scripts\pythonw.exe" wechat_summary_gui.py
    exit /b 0
)

:console_mode
".venv\Scripts\python.exe" wechat_summary_gui.py
if errorlevel 1 (
    echo.
    echo [ERROR] The program exited abnormally. See logs\ and the console above.
    pause
)
endlocal
