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
    --dir|--bin)
      if [[ -z "${2:-}" || "$2" == --* ]]; then
        echo "aiperf: $1 requires a path" >&2
        exit 2
      fi
      if [[ "$1" == --dir ]]; then INSTALL_DIR="$2"; else BIN_DIR="$2"; fi
      shift 2 ;;
    -h|--help)
      echo "Usage: install.sh [--dir PATH] [--bin PATH]"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

command -v git >/dev/null 2>&1 || { echo "aiperf: git is required" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "aiperf: python3 (3.9+) is required" >&2; exit 1; }

# Recognize only our launcher for this checkout, including the original double-quoted form.
printf -v previous '#!/usr/bin/env bash\nexec python3 "%s/scripts/perfctl.py" "$@"\n' "$INSTALL_DIR"
INSTALL_DIR=$(realpath -m -- "$INSTALL_DIR")
BIN_DIR=$(realpath -m -- "$BIN_DIR")
CLI="$BIN_DIR/perfctl"
printf -v launcher '#!/usr/bin/env bash\nexec python3 %q "$@"\n' "$INSTALL_DIR/scripts/perfctl.py"
our_launcher() {
  [[ -f "$CLI" && ! -L "$CLI" ]] || return 1
  cmp -s "$CLI" <(printf '%s' "$launcher") || cmp -s "$CLI" <(printf '%s' "$previous")
}
if [[ -e "$CLI" || -L "$CLI" ]] && ! our_launcher; then
  echo "aiperf: refusing to replace $CLI; choose another directory with --bin" >&2
  exit 1
fi

if [[ -d "$REPO_URL" ]]; then
  REPO_URL=$(realpath -- "$REPO_URL")
fi
if [[ -d "$INSTALL_DIR/.git" ]]; then
  if ! origin=$(git -C "$INSTALL_DIR" config --get remote.origin.url) || [[ "${origin%.git}" != "${REPO_URL%.git}" ]]; then
    echo "aiperf: $INSTALL_DIR has a different origin; choose another directory with --dir" >&2
    exit 1
  fi
  echo "Updating ai-perf-harness in $INSTALL_DIR..."
  git -C "$INSTALL_DIR" pull --ff-only
else
  echo "Cloning ai-perf-harness into $INSTALL_DIR..."
  mkdir -p "$(dirname "$INSTALL_DIR")"
  git clone --depth 1 -- "$REPO_URL" "$INSTALL_DIR"
fi
[[ -f "$INSTALL_DIR/scripts/perfctl.py" ]] || { echo "aiperf: missing scripts/perfctl.py in $INSTALL_DIR" >&2; exit 1; }

mkdir -p "$BIN_DIR"
tmp=$(mktemp "$BIN_DIR/.perfctl.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
printf '%s' "$launcher" > "$tmp"
chmod 755 "$tmp"
mv -T -- "$tmp" "$CLI"
trap - EXIT

echo ""
echo "Installed ai-perf-harness:"
echo "  Repo : $INSTALL_DIR"
echo "  CLI  : $CLI"
echo ""
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  printf 'Add to your PATH:  export PATH=%q:"$PATH"\n' "$BIN_DIR"
fi
echo "Verify:            perfctl --help"
echo "Claude Code plugin: claude plugin marketplace add umairjavaid/ai-perf-harness && claude plugin install aiperf@aiperf"
