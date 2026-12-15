@echo off
REM ============================================================
REM  WeChat Group Chat Summary Assistant - smart installer
REM  Delegates environment inspection, auto-installation of
REM  missing components, .venv self-healing, and pip mirror
REM  fallback to tools\setup_env.ps1.
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0"
setlocal EnableExtensions

set "PS_ARGS="
set "NO_PAUSE=0"

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="--check-only" (
    set "PS_ARGS=%PS_ARGS% -CheckOnly"
) else if /I "%~1"=="--rebuild" (
    set "PS_ARGS=%PS_ARGS% -ForceRebuildVenv"
) else if /I "%~1"=="--non-interactive" (
    set "PS_ARGS=%PS_ARGS% -NonInteractive"
) else if /I "%~1"=="--skip-wechat" (
    set "PS_ARGS=%PS_ARGS% -SkipWeChatCheck"
) else if /I "%~1"=="--no-pause" (
    set "NO_PAUSE=1"
) else (
    echo [WARN] Unknown option ignored: %~1
)
shift
goto :parse_args

:args_done
if not exist "%~dp0tools\setup_env.ps1" (
    echo [ERROR] Missing installer script: "%~dp0tools\setup_env.ps1"
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

where powershell.exe >nul 2>nul
if errorlevel 1 (
    echo [ERROR] powershell.exe was not found in PATH.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\setup_env.ps1"%PS_ARGS%
set "EXIT_CODE=%errorlevel%"

if "%NO_PAUSE%"=="0" (
    echo.
    pause
)

endlocal & exit /b %EXIT_CODE%
