@echo off
rem Gera o executavel portatil: dist\Dublador\Dublador.exe e dist\Dublador-Windows.zip
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (echo Rode instalar.bat primeiro. & pause & exit /b 1)
venv\Scripts\python -m pip install -q pyinstaller
if not defined DUBLADOR_FFMPEG set DUBLADOR_FFMPEG=C:\ffmpeg\ffmpeg.exe
if not exist "%DUBLADOR_FFMPEG%" (echo ffmpeg.exe nao encontrado em %DUBLADOR_FFMPEG%. Defina DUBLADOR_FFMPEG. & pause & exit /b 1)
venv\Scripts\pyinstaller --noconfirm --clean --distpath dist --workpath build empacotar\dublador.spec
if errorlevel 1 (echo ERRO ao gerar o executavel. & pause & exit /b 1)
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Dublador' -DestinationPath 'dist\Dublador-Windows.zip' -Force"
echo.
echo Pronto: dist\Dublador-Windows.zip
pause
