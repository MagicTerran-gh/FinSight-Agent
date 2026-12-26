@echo off
cd /d "%~dp0"
set "FINSIGHT_POSTGRES="
set "FINSIGHT_REDIS="
set "FINSIGHT_PASSWORD="
set "FINSIGHT_EMBED_MODEL="
set "LANGSMITH_TRACING=false"
set "LANGCHAIN_TRACING_V2=false"
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip check || goto failed
"%PY%" -X utf8 -m unittest discover -v || goto failed
"%PY%" -X utf8 eval_agent.py || goto failed
"%PY%" -X utf8 retrieval.py || goto failed
echo All checks passed.
pause
exit /b 0
:failed
echo Verification failed.
pause
exit /b 1
