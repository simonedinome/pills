#!/usr/bin/env bash
# One-time setup of a Codespace / dev container for pillole. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v ffmpeg >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y --no-install-recommends ffmpeg
fi

if ! command -v uv >/dev/null 2>&1; then
  python3 -m pip install --user --quiet uv
  export PATH="$HOME/.local/bin:$PATH"
fi

uv sync

mkdir -p input
if [ ! -f config.yaml ]; then
  cat > config.yaml <<'YAML'
# Created by .devcontainer/setup.sh: Gemini for transcription, segmentation and blur.
# The key comes from the Codespaces secret PILLOLE_GEMINI_API_KEY, never from this file.
providers: {stt: gemini, llm: gemini, pii: llm}
YAML
fi

echo "pillole pronto: uv run pillole --help"
