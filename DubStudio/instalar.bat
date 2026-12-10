@echo off
setlocal
cd /d "%~dp0"
echo [1/5] Preparando Python e FFmpeg locais...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap.ps1"
if errorlevel 1 (
  echo Falha ao preparar os componentes locais.
  pause
  exit /b 1
)
set "PATH=%CD%\bin;%PATH%"
set "LOCAL_PYTHON=%CD%\runtime\python\python.exe"
echo [2/5] Verificando ambiente virtual...
rem Recria a .venv se o Python dela nao abrir (pasta copiada de outro computador
rem ou movida) ou nao for 3.12. Testar o Python funciona mesmo com a pasta renomeada.
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>nul
  if errorlevel 1 (
    echo Recriando ambiente que pertence a outro computador...
    rmdir /s /q ".venv"
  )
)
if not exist ".venv\Scripts\python.exe" "%LOCAL_PYTHON%" -m venv .venv
echo [3/5] Atualizando instalador...
".venv\Scripts\python.exe" -m pip install --upgrade pip wheel setuptools
echo [4/5] Configurando aceleracao NVIDIA quando disponivel...
nvidia-smi >nul 2>nul
if not errorlevel 1 ".venv\Scripts\python.exe" -m pip install --upgrade torch==2.8.0+cu128 torchaudio==2.8.0+cu128 torchvision==0.23.0+cu128 --index-url https://download.pytorch.org/whl/cu128
echo [5/5] Instalando interface, voz local e WhisperX...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo A instalacao completa falhou. Tentando instalar o aplicativo base...
  ".venv\Scripts\python.exe" -m pip install -r requirements-base.txt
)
echo.
echo Instalacao concluida. Execute iniciar.bat.
pause
