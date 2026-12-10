@echo off
setlocal
cd /d "%~dp0"
set "PATH=%CD%\bin;%PATH%"
set "HF_HOME=%CD%\models\cache\huggingface"
set "TORCH_HOME=%CD%\models\cache\torch"
set "XDG_CACHE_HOME=%CD%\models\cache"
set "PYTHONNOUSERSITE=1"
if not exist ".venv\Scripts\python.exe" (
  echo Ambiente ainda nao instalado. Execute instalar.bat primeiro.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
