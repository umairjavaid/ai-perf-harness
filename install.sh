#!/usr/bin/env bash
# One-line installer for ai-perf-harness (MIT)
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/umairjavaid/ai-perf-harness/main/install.sh | bash -s -- --dir ~/ai-perf-harness
set -euo pipefail

REPO_URL="${AIPERF_REPO_URL:-https://github.com/umairjavaid/ai-perf-harness.git}"
INSTALL_DIR="${AIPERF_INSTALL_DIR:-$HOME/.local/share/ai-perf-harness}"
BIN_DIR="${AIPERF_BIN_DIR:-$HOME/.local/bin}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --bin) BIN_DIR="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: install.sh [--dir PATH] [--bin PATH]"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

command -v git >/dev/null 2>&1 || { echo "aiperf: git is required" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "aiperf: python3 (3.9+) is required" >&2; exit 1; }

if [[ -d "$INSTALL_DIR/.git" ]]; then
  echo "Updating ai-perf-harness in $INSTALL_DIR..."
  git -C "$INSTALL_DIR" pull --ff-only
else
  echo "Cloning ai-perf-harness into $INSTALL_DIR..."
  mkdir -p "$(dirname "$INSTALL_DIR")"
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/perfctl" <<EOF
#!/usr/bin/env bash
exec python3 "$INSTALL_DIR/scripts/perfctl.py" "\$@"
EOF
chmod +x "$BIN_DIR/perfctl"

echo ""
echo "Installed ai-perf-harness:"
echo "  Repo : $INSTALL_DIR"
echo "  CLI  : $BIN_DIR/perfctl"
echo ""
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo "Add to your PATH:  export PATH=\"$BIN_DIR:\$PATH\""
fi
echo "Verify:            perfctl --help"
echo "Claude Code plugin: claude plugin marketplace add umairjavaid/ai-perf-harness && claude plugin install aiperf@aiperf"
