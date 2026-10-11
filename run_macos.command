#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Finder khởi chạy .command với PATH tối giản, không có Homebrew.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export LANG="en_US.UTF-8"
export LC_CTYPE="en_US.UTF-8"
export LC_ALL="en_US.UTF-8"

if [ ! -x ".venv/bin/python" ]; then
    "$SCRIPT_DIR/setup_macos.sh"
fi

exec "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/main.py" "$@"
