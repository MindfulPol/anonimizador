#!/bin/zsh
# Doble clic en el Finder para abrir el Anonimizador.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0

if ! command -v uv >/dev/null; then
  echo "Instalando uv, solo la primera vez..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
if ! command -v ollama >/dev/null; then
  if command -v brew >/dev/null; then brew install ollama
  else echo "Instala Ollama desde https://ollama.com/download y vuelve a abrir este archivo."; read; exit 1; fi
fi
if ! curl -s http://127.0.0.1:11434/api/tags >/dev/null; then
  (nohup ollama serve >/dev/null 2>&1 &); sleep 4
fi
if [ ! -f .preparado ]; then
  echo "Preparando modelos, solo la primera vez. Puede tardar un rato..."
  uv run --python 3.12 python -m anonimizador.preparar && touch .preparado
fi
uv run --python 3.12 anonimizador-web
