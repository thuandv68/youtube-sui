#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

if command -v python3.13 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3.13)"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
else
    echo "Không tìm thấy Python 3. Cài Python 3.13 bằng Homebrew: brew install python@3.13" >&2
    exit 1
fi

PYTHON_VERSION="$($PYTHON_BIN -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
case "$PYTHON_VERSION" in
    3.10|3.11|3.12|3.13) ;;
    *)
        echo "Footage Finder AI cần Python 3.10–3.13; đang tìm thấy $PYTHON_VERSION." >&2
        echo "Khuyến nghị: brew install python@3.13" >&2
        exit 1
        ;;
esac

if [ ! -x ".venv/bin/python" ]; then
    echo "Tạo môi trường Python bằng $PYTHON_BIN..."
    "$PYTHON_BIN" -m venv .venv
fi

echo "Cài/cập nhật dependencies..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo
echo "Đã thiết lập xong. Mở app bằng cách double-click run_macos.command"
if ! command -v aria2c >/dev/null 2>&1; then
    echo "Gợi ý: brew install aria2 để tăng tốc download (app vẫn chạy nếu không có)."
fi
