@echo off
rem Registry Backup & Restore - launcher
rem ASCII only: safe under any Windows CMD code page (GBK / UTF-8)
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.8+ was not found in PATH.
    echo Please install Python from https://www.python.org/ and try again.
    pause
    exit /b 1
)

python -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] tkinter is not available in this Python installation.
    echo Please reinstall Python and make sure "tcl/tk and IDLE" is checked.
    pause
    exit /b 1
)

where pythonw >nul 2>nul
if errorlevel 1 (
    start "" python "%~dp0main.py"
) else (
    start "" pythonw "%~dp0main.py"
)
exit /b 0
