"""Điểm vào của Youtube Suite AI.

Copyright (c) 2026 Dương Nguyễn. All rights reserved.
"""

from __future__ import annotations

import argparse

from app.bootstrap import run_app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Youtube Suite AI")
    parser.add_argument(
        "--csv",
        help="CSV project cần nạp ngay sau khi khởi động.",
    )
    parser.add_argument(
        "--export-dir",
        help=(
            "Thư mục lưu footage tải về. Nếu bỏ trống, dùng thư mục mặc định "
            "hiện tại nằm cạnh file CSV."
        ),
    )
    args = parser.parse_args()
    raise SystemExit(
        run_app(
            initial_csv=args.csv,
            initial_export_dir=args.export_dir,
        )
    )
