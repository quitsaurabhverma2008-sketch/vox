@echo off
REM ─────────────────────────────────────────────────────────────
REM  VOX · AI Calling Agent - one-command installer (Windows)
REM  Usage: double-click, or run:  install.bat
REM ─────────────────────────────────────────────────────────────
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ▸ 1/6 Checking Python 3.10+ ...
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo   Python not found. Install from https://python.org ^(tick "Add to PATH"^) then re-run.
    pause & exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)"
if %errorlevel% neq 0 (
    echo   Python 3.10+ required. Please upgrade.
    pause & exit /b 1
)
echo   [OK] Python found

echo ▸ 2/6 Checking Node.js 18+ ...
where node >nul 2>nul
if %errorlevel% neq 0 (
    echo   Node not found. Install LTS from https://nodejs.org then re-run.
    pause & exit /b 1
)
echo   [OK] Node found

echo ▸ 3/6 Checking ffmpeg (optional, for WhatsApp voice notes) ...
where ffmpeg >nul 2>nul && (echo   [OK] ffmpeg found) || (
    echo   [WARN] ffmpeg missing - winget install ffmpeg  ^| choco install ffmpeg
)

echo ▸ 4/6 Creating virtual environment ...
if not exist venv python -m venv venv
call venv\Scripts\activate.bat
echo   [OK] venv ready

echo ▸ 5/6 Installing Python dependencies (~150 MB first run) ...
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q
echo   [OK] Python packages installed

echo ▸ 6/6 Installing WhatsApp sidecar deps (npm) ...
pushd whatsapp\sidecar
if not exist node_modules call npm install --no-audit --no-fund --allow-git=all
popd
echo   [OK] sidecar ready

where ollama >nul 2>nul && (echo [OK] Ollama present) || (
    echo [INFO] Ollama nahi hai? Groq free key chalega — ya: winget install Ollama.Ollama
)

echo.
echo ══════════════════════════════════════════════════
echo   VOX installed!
echo   Web UI : venv\Scripts\activate ^&^& python main.py
echo            → http://localhost:8000
echo   TUI    : python tui.py
echo   Setup  : python main.py --setup
echo ══════════════════════════════════════════════════
pause
