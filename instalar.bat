@echo off
cd /d "%~dp0"
echo Criando ambiente Python limpo em "%~dp0venv" ...
if exist venv rmdir /s /q venv
py -3.12 -m venv venv 2>nul || python -m venv venv
if errorlevel 1 (echo ERRO: Python nao encontrado. & pause & exit /b 1)
venv\Scripts\python -m pip install --upgrade pip
venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 (echo ERRO na instalacao dos pacotes. & pause & exit /b 1)
where ffmpeg >nul 2>nul || echo AVISO: ffmpeg nao esta no PATH. Instale o ffmpeg antes de usar.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0criar_atalho.ps1"
echo.
echo Instalacao concluida. Abra o "Dublador" pela Area de Trabalho.
pause
