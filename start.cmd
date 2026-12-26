@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -c "import studio, mcp, workflow, langchain_openai, langchain_ollama" 2>nul
if errorlevel 1 ".venv\Scripts\python.exe" -m pip install -r requirements.lock
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -X utf8 studio.py --open
if not errorlevel 1 exit /b
:fail
pause
