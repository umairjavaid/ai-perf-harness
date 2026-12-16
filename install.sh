#!/bin/sh
# Manual install (alternative to the Claude Code plugin). See scripts/install.py --help.
exec python3 "$(dirname "$0")/scripts/install.py" "$@"
