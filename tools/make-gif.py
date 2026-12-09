#!/usr/bin/env python3
"""Render demo.cast's first turn as a GIF and a still for external listings.

    tools/make-gif.py            -> demo.gif and demo-still.png
    tools/make-gif.py --still    -> demo-still.png only

Requires agg, Pillow, and the Source Code Pro and DejaVu Sans fonts.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Final

try:
    from PIL import Image
except ImportError:
    sys.exit("make-gif: Pillow needed to write the still")

ROOT: Final = Path(__file__).resolve().parent.parent

# Cut between the empty prompt at 14.1s and the next question at 19.1s.
CUT: Final = 18.5

# The first answer, with the banner still in shot; shared with make-poster.sh's card.
STILL_AT: Final = 16.0

# Source Code Pro lacks braille; pin the fallback so installed fonts cannot change the spinner.
FONT: Final = "Source Code Pro,DejaVu Sans"


def trim(src: Path, dst: Path, cut: float) -> float:
    """Copy the header and events through `cut` seconds; return the kept duration.

    Trim before agg applies speed and idle limits so `cut` uses recording time.
    """
    at = 0.0
    kept: list[str] = []
    with src.open() as f:
        header = f.readline().rstrip("\n")
        for line in f:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            # Asciicast v3 timestamps are intervals, not absolute times.
            interval: float = json.loads(line)[0]
            if at + interval > cut:
                break
            at += interval
            kept.append(line)
    dst.write_text(header + "\n" + "\n".join(kept) + "\n")
    print(f"make-gif: kept {len(kept)} events, {at:.1f}s")
    return at


def agg(cast: Path, out: Path, **options: str | float) -> None:
    """Render cast to out; each keyword is one of agg's long options, with dashes as underscores."""
    flags = [f"--{name.replace('_', '-')}={value}" for name, value in options.items()]
    subprocess.run(["agg", "--quiet", *flags, str(cast), str(out)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render demo.gif and demo-still.png.")
    parser.add_argument("--still", action="store_true", help="write the still only")
    args = parser.parse_args()

    if shutil.which("agg") is None:
        sys.exit("make-gif: no agg on PATH (yay -S asciinema-agg-bin)")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        trimmed = tmp / "turn1.cast"
        kept = trim(ROOT / "demo.cast", trimmed, CUT)

        if not args.still:
            agg(
                trimmed,
                ROOT / "demo.gif",
                text_font_family=FONT,
                font_size=20,
                idle_time_limit=1.5,
                last_frame_duration=4,
            )
            print("make-gif: wrote demo.gif")

        # Disable idle trimming so --select uses recording time. The trimmed recording ends at
        # its last event, which can come before STILL_AT with the screen already as it will be.
        at = min(STILL_AT, kept)
        still = tmp / "still.gif"
        agg(
            trimmed,
            still,
            text_font_family=FONT,
            font_size=28,
            idle_time_limit=1000,
            select=at,
        )

        frame = Image.open(still).convert("RGB")
        quantized = frame.quantize(
            colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
        )
        quantized.save(ROOT / "demo-still.png", optimize=True)
        print(f"make-gif: wrote demo-still.png at t={at:.1f}s")


if __name__ == "__main__":
    main()
