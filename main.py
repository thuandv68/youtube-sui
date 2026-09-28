"""Entry point cho Footage Finder AI."""

from __future__ import annotations

import argparse

from app.bootstrap import run_app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Footage Finder AI")
    parser.add_argument(
        "--csv",
        help="CSV project to load immediately after startup.",
    )
    parser.add_argument(
        "--export-dir",
        help=(
            "Folder used for downloaded footage. If omitted, the current "
            "default next to the CSV is used."
        ),
    )
    args = parser.parse_args()
    raise SystemExit(
        run_app(
            initial_csv=args.csv,
            initial_export_dir=args.export_dir,
        )
    )
