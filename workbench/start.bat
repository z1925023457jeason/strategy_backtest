@echo off
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
  python server.py --port 8765 --open
) else (
  py -3 server.py --port 8765 --open
)
pause
