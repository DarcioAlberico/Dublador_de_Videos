@echo off
if not exist "%~dp0venv\Scripts\pythonw.exe" (echo Rode instalar.bat primeiro. & pause & exit /b 1)
start "" "%~dp0venv\Scripts\pythonw.exe" "%~dp0dublador_gui.pyw" %*
