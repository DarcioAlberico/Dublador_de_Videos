@echo off
setlocal
set PYTHONIOENCODING=utf-8
if not exist "%~dp0venv\Scripts\python.exe" (echo Rode instalar.bat primeiro. & pause & exit /b 1)
if "%~1"=="" (echo Uso: arraste videos ou pastas sobre este arquivo, ou: dublar.bat PASTA [--voz francisca] [--so-preparar] [--tradutor claude] & pause & exit /b 1)
"%~dp0venv\Scripts\python.exe" "%~dp0dublar.py" %*
pause
