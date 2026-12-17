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
# Decide GPU vs CPU from the hardware, not from habit: an NVIDIA card without a working driver is a stop.
NV_PCI=""
for d in /sys/bus/pci/devices/*; do
  [ "$(cat "$d/vendor" 2>/dev/null)" = 0x10de ] || continue
  case "$(cat "$d/class" 2>/dev/null)" in 0x0300*|0x0302*|0x0380*) NV_PCI="$NV_PCI $(basename "$d")=$(basename "$(readlink "$d/driver" 2>/dev/null)" 2>/dev/null || echo none)";; esac
done
GPU_OK=0; command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1 && GPU_OK=1
if [ -n "$NV_PCI" ] && [ "$GPU_OK" = 0 ] && [ "${AIPERF_ALLOW_CPU_FALLBACK:-0}" != 1 ]; then
  echo "STOP: NVIDIA GPU found (${NV_PCI# }) but the NVIDIA driver is not working, so vLLM cannot use it." >&2
  echo "Fix (a human runs this): sudo ubuntu-drivers install && sudo reboot   then re-run this script." >&2
  echo "Or, to knowingly use the much slower CPU backend: AIPERF_ALLOW_CPU_FALLBACK=1 $0 $*" >&2
  exit 3
fi
if [ "$MODE" = auto ]; then
  if [ "$GPU_OK" = 1 ]; then MODE=gpu; else MODE=cpu; fi
fi
if [ "$MODE" = gpu ] && [ "$GPU_OK" = 0 ]; then echo "STOP: gpu mode asked but no working NVIDIA GPU" >&2; exit 3; fi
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
