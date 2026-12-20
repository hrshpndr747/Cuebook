@echo off
setlocal
cd /d "%~dp0"
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
  py -3 -B cuebook.py
  if errorlevel 1 pause
  exit /b
)
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
  python -B cuebook.py
  if errorlevel 1 pause
  exit /b
)
echo Please install Python 3.10 or newer from https://www.python.org/downloads/
echo Then start Cuebook again.
pause
