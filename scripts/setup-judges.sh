#!/usr/bin/env bash
# Install the audio-language judges for `copyist evaluate --judge qwen-omni|flamingo`
# (docs/song-evaluator.md): llama.cpp built with Metal, and the GGUF weights.
#   scripts/setup-judges.sh qwen-omni   # Qwen3-Omni-30B-A3B-Instruct, Apache 2.0, ~20 GB
#   scripts/setup-judges.sh flamingo    # NVIDIA Music Flamingo, non-commercial (evaluation only), ~9 GB
# Weights are fetched here, never committed.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
home="${COPYIST_JUDGE_DIR:-$root/.cache/judge}"
mkdir -p "$home/models"
if [ ! -x "$home/llama.cpp/build/bin/llama-server" ]; then
  [ -d "$home/llama.cpp" ] || git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$home/llama.cpp"
  cmake -S "$home/llama.cpp" -B "$home/llama.cpp/build" -DGGML_METAL=ON -DLLAMA_CURL=OFF -DCMAKE_BUILD_TYPE=Release
  cmake --build "$home/llama.cpp/build" -j 8 --target llama-server llama-mtmd-cli
fi
get() {  # get REPO FILE DEST
  [ -s "$home/models/$3" ] && return 0
  mkdir -p "$(dirname "$home/models/$3")"
  curl -fL --retry 4 -o "$home/models/$3.part" "https://huggingface.co/$1/resolve/main/$2"
  mv "$home/models/$3.part" "$home/models/$3"
}
judges=("$@")
[ ${#judges[@]} -eq 0 ] && judges=(qwen-omni flamingo)
for judge in "${judges[@]}"; do
  case "$judge" in
    qwen-omni)
      get ggml-org/Qwen3-Omni-30B-A3B-Instruct-GGUF mmproj-Qwen3-Omni-30B-A3B-Instruct-Q8_0.gguf qwen3-omni/mmproj-Q8_0.gguf
      get ggml-org/Qwen3-Omni-30B-A3B-Instruct-GGUF Qwen3-Omni-30B-A3B-Instruct-Q4_K_M.gguf qwen3-omni/Qwen3-Omni-Q4_K_M.gguf ;;
    flamingo)
      get henry1477/music-flamingo-gguf mmproj-music-flamingo-bf16.gguf music-flamingo/mmproj-bf16.gguf
      get henry1477/music-flamingo-gguf music-flamingo-Q8_0.gguf music-flamingo/music-flamingo-Q8_0.gguf ;;
    *) echo "Unknown judge: $judge (qwen-omni or flamingo)"; exit 2 ;;
  esac
done
echo "Judges ready: copyist evaluate --judge qwen-omni --judge flamingo SONG.wav"
