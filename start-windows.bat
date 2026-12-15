@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul || (echo Install Python 3.11 or newer from python.org first, then run this again. & pause & exit /b 1)
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate.bat
pip install -q fastapi "sqlalchemy>=2" uvicorn anthropic httpx python-multipart
if not exist admin-token.txt (
  powershell -NoProfile -Command "-join ((48..57)+(97..122) | Get-Random -Count 24 | % {[char]$_})" > admin-token.txt
)
set /p KUMBUKUMBU_ADMIN_TOKEN=<admin-token.txt
python -m kumbukumbu init-db
echo.
echo Open http://127.0.0.1:8000  (sign in with any user name; password is in admin-token.txt)
echo Keep this window open. Press Ctrl+C to stop.
python -m kumbukumbu serve
