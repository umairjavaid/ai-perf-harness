#!/usr/bin/env bash
# Install vLLM into a self-contained directory: no sudo, nothing outside DIR.
#   ./setup_vllm.sh [DIR] [cpu|gpu|auto]
# Creates DIR/bin/uv, a uv-managed Python 3.12 in DIR/python, the venv DIR/.venv, and DIR/env.sh
# (source it before serving: it sets LD_PRELOAD for the CPU wheel and keeps caches inside DIR).
set -euo pipefail
DIR="$(mkdir -p "${1:-$HOME/temp/vllm}" && cd "${1:-$HOME/temp/vllm}" && pwd)"
MODE="${2:-auto}"
export UV_PYTHON_INSTALL_DIR="$DIR/python" UV_CACHE_DIR="$DIR/cache/uv" HF_HOME="$DIR/cache/hf"
mkdir -p "$DIR/bin"
if [ ! -x "$DIR/bin/uv" ]; then
  curl -fsSL "https://github.com/astral-sh/uv/releases/latest/download/uv-$(uname -m)-unknown-linux-gnu.tar.gz" \
    | tar -xz -C "$DIR/bin" --strip-components=1
fi
UV="$DIR/bin/uv"
if [ "$MODE" = auto ]; then
  if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then MODE=gpu; else MODE=cpu; fi
fi
[ -d "$DIR/.venv" ] || "$UV" venv --python 3.12 --seed --managed-python "$DIR/.venv"
export VIRTUAL_ENV="$DIR/.venv"
if [ "$MODE" = gpu ]; then
  "$UV" pip install vllm --torch-backend auto
else
  V="${VLLM_VERSION:-$(curl -fsSL https://api.github.com/repos/vllm-project/vllm/releases/latest | python3 -c 'import json,sys;print(json.load(sys.stdin)["tag_name"].lstrip("v"))')}"
  "$UV" pip install "https://github.com/vllm-project/vllm/releases/download/v${V}/vllm-${V}+cpu-cp38-abi3-manylinux_2_34_x86_64.whl" --torch-backend cpu
fi
IOMP="$(find "$DIR/.venv" -name 'libiomp5.so' | head -1 || true)"
cat > "$DIR/env.sh" <<ENV
export VIRTUAL_ENV="$DIR/.venv" PATH="$DIR/.venv/bin:$DIR/bin:\$PATH"
export HF_HOME="$DIR/cache/hf" UV_CACHE_DIR="$DIR/cache/uv" VLLM_MODE="$MODE"
ENV
[ -n "$IOMP" ] && echo "export LD_PRELOAD=\"$IOMP\${LD_PRELOAD:+:\$LD_PRELOAD}\"" >> "$DIR/env.sh"
"$DIR/.venv/bin/python" -c 'import vllm; print("vllm", vllm.__version__)'
echo "mode=$MODE  env file: $DIR/env.sh  libiomp5: ${IOMP:-not found}"
