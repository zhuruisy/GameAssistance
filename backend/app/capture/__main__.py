"""Command-line entry point for one-shot window capture."""

import sys
from datetime import datetime

from app.capture import CAPTURES_DIR, capture_one_frame


def main() -> None:
    if len(sys.argv) != 2:
        print(
            "Usage: uv --directory backend run python -m app.capture "
            '"<part of the window title>"'
        )
        raise SystemExit(1)

    CAPTURES_DIR.mkdir(exist_ok=True)
    output_path = CAPTURES_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.png"
    width, height = capture_one_frame(sys.argv[1], output_path)
    print(f"Saved a {width}x{height} frame to {output_path}")


if __name__ == "__main__":
    main()
