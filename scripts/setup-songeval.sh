#!/usr/bin/env bash
# Install SongEval (an automatic song judge) into .cache/judge/songeval for
# `copyist evaluate`. See docs/song-evaluator.md. Its code and weights are
# non-commercial: fetched here, never committed, internal evaluation only.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
home="${COPYIST_SONGEVAL_DIR:-$root/.cache/judge/songeval}"
mkdir -p "$home"
if [ ! -d "$home/src" ]; then
  git clone --depth 1 https://github.com/ASLP-lab/SongEval.git "$home/src"
fi
uv venv -p 3.11 "$home/env"
uv pip install --python "$home/env/bin/python" \
  librosa==0.11.0 torch==2.7.0 torchaudio==2.7.0 muq==0.1.0 hydra-core==1.3.2 transformers==4.51.3 safetensors soundfile
# MuQ's weights (about 1.2 GB) download from Hugging Face on first use.
echo "SongEval is ready: copyist evaluate SONG.wav"
