@echo off
chcp 65001 >nul
title Anonimizador
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Programs\Ollama;%PATH%"
rem Gráficas integradas Intel Arc / AMD: Ollama las usa vía Vulkan
set OLLAMA_VULKAN=1
set OLLAMA_FLASH_ATTENTION=1
set OLLAMA_KV_CACHE_TYPE=q8_0

where uv >nul 2>nul
if errorlevel 1 (
  echo Instalando uv, solo la primera vez...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

where ollama >nul 2>nul
if errorlevel 1 (
  echo Instalando Ollama, solo la primera vez...
  winget install -e --id Ollama.Ollama
  set "PATH=%LOCALAPPDATA%\Programs\Ollama;%PATH%"
)

curl -s http://127.0.0.1:11434/api/tags >nul 2>nul
if errorlevel 1 (
  start "" /min ollama serve
  timeout /t 5 /nobreak >nul
)

if not exist ".preparado" (
  echo Preparando modelos, solo la primera vez. Puede tardar un rato...
  rem Comando "anonimizador" en la terminal, para usarlo también desde Claude Code
  uv tool install --python 3.12 --editable . --force
  uv tool update-shell
  uv run --python 3.12 python -m anonimizador.preparar && echo ok> .preparado
)

uv run --python 3.12 anonimizador-web
pause
