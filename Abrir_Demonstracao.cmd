@echo off
setlocal
cd /d "%~dp0"
title FrotaGestor - Instalacao automatica e execucao
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Instalar_e_Abrir.ps1" -Modo demonstracao
if errorlevel 1 (
    echo.
    echo Falha ao preparar ou iniciar o FrotaGestor. Confira as mensagens acima.
    pause
)
endlocal
