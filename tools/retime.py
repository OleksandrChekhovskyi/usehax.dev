#!/usr/bin/env python3
"""Retime a hax recording for the hero's player: shorten the model's waits, slow down its edits.

    tools/retime.py takes/demo.cast demo.cast

The player replays demo.cast at its recorded pace, so the timing is decided here:

- Waits, where only hax's spinner changes, shrink to a few seconds. Frames are dropped rather
  than played faster, so the spinner turns at its usual pace while its elapsed time races.
- Silences that end in output (a command running, a reply starting) shrink the same way.
- A burst of output taller than the screen, such as a batch of edits, unfolds a line at a time,
  stopping for a glimpse as each tool block closes, so that it shows there was more than the last
  screenful. A burst that fits the screen plays as recorded, since it can all be seen anyway.
- After each finished turn, its answer is held long enough to read before the next prompt.
- Other output, typing included, plays a little faster than recorded.

The rules follow the retiming of the Ubuntu Summit 26.10 talk's demo videos, tuned for a page
where nobody narrates: slower edits, and time to read each answer.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Final

GLYPHS: Final = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
FRAME: Final = (
    r"\x1b\[\?2026h\x1b\[0m\r\x1b\[2m[" + GLYPHS + r"] [^\x1b]*\x1b\[0m\x1b\[J\r\x1b\[\?2026l"
)
SPINNER_ONLY: Final = re.compile(f"(?:{FRAME})+")
SYNC: Final = re.compile(r"\x1b\[\?2026[hl]")
UP: Final = re.compile(r"\x1b\[(\d*)A")
# A newline, or hax clearing its live area to write above it (save, erase line, restore).
PIECE_BREAK: Final = re.compile(r"(\n|\r\x1b7\x1b\[K\x1b8)")
VISIBLE: Final = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[78]|[\r\n]")
SGR: Final = re.compile(r"\x1b\[[0-9;]*m")
# The usage line that ends a turn, such as "9s · 9.1k / 872k (1%) · ~$0.046".
TURN_STATS: Final = re.compile(r"\d+s · [\d.]+k? / [\d.]+[kM]? \(\d+%\)")
BLOCK_END: Final = "└"  # the corner that closes a tool's output or diff

FRAME_STEP: Final = 0.08  # hax's spinner period
WAIT_KEEP: Final = 3.0  # waits up to this long play as recorded
WAIT_RATE: Final = 12  # longer ones play the rest this many times faster...
WAIT_MAX: Final = 4.0  # ...up to this long
TEXT_RATE: Final = 1.5  # output that follows output, such as typing, plays this much faster
BLOCK_GAP: Final = 0.02  # events this close together belong to one burst
LIVE_LINES: Final = 4  # rows hax keeps at the bottom for its status and input
LINES_PER_SECOND: Final = 60  # a burst taller than the screen unfolds at this rate
READ_MIN: Final = 5.0  # an answer stays this long at least before the next prompt...
READ_MAX: Final = 8.0  # ...and at most this long, however long the person paused


def wait_length(d: float) -> float:
    return d if d <= WAIT_KEEP else min(WAIT_KEEP + (d - WAIT_KEEP) / WAIT_RATE, WAIT_MAX)


def new_lines(data: str) -> int:
    """Lines added to the screen: newlines less cursor-up moves, so redrawing hax's live area at
    the bottom (up, rewrite, down) counts as nothing."""
    return data.count("\n") - sum(int(n or 1) for n in UP.findall(data))


def pause_after_block(lines: int) -> float:
    """How long an unfolding burst stops at a closed block of `lines`: a glimpse, enough to see
    that the block is there, not to read it."""
    return min(0.15 + 0.015 * lines, 0.5)


def unfold(data: str) -> list[str]:
    """Split a burst into one piece per line of visible output. Pieces also break where hax
    starts writing above its live area, so a pause between them shows the live area drawn."""
    parts = PIECE_BREAK.split(SYNC.sub("", data))
    pieces = [parts[0]]
    for start, rest in zip(parts[1::2], parts[2::2]):
        if not VISIBLE.sub("", pieces[-1]).strip():
            pieces[-1] += start + rest
        else:
            pieces.append(start + rest)
    return pieces


def ends_turn(data: str) -> bool:
    return TURN_STATS.search(SGR.sub("", data)) is not None


def load(path: Path) -> tuple[str, list[list[Any]]]:
    lines = path.read_text().splitlines()
    return lines[0], [json.loads(line) for line in lines[1:] if line.strip()]


def write(path: Path, header: str, out: list[list[Any]]) -> None:
    """Write `out`, whose times are absolute, as asciicast v3's intervals."""
    with path.open("w") as f:
        f.write(header + "\n")
        prev = 0.0
        for t, kind, data in out:
            f.write(json.dumps([round(max(t - prev, 0.0), 6), kind, data]) + "\n")
            prev = max(t, prev)


def retime(header: str, events: list[list[Any]]) -> list[list[Any]]:
    """Return `events` with absolute output times, retimed as the module docstring describes."""
    screen_lines = json.loads(header)["term"]["rows"] - LIVE_LINES
    at, times = 0.0, []
    for interval, _, _ in events:
        at += interval
        times.append(at)

    def is_spinner(i: int) -> bool:
        return events[i][1] == "o" and SPINNER_ONLY.fullmatch(events[i][2]) is not None

    out: list[list[Any]] = []  # [absolute output time, kind, data]
    clock = 0.0  # output time of the last emitted event
    last = 0.0  # input time of the last consumed event
    hold = 0.0  # stillness owed before the next event
    reading = False  # a turn just ended; the next pause is for reading its answer
    i = 0
    while i < len(events):
        gap = times[i] - last
        if is_spinner(i):
            j = i
            while j + 1 < len(events) and is_spinner(j + 1):
                j += 1
            end = times[j + 1] if j + 1 < len(events) else times[j]
            real = end - times[i]
            short = wait_length(real)
            start = clock + gap + hold
            hold = 0.0
            scale = short / real if real else 1.0
            bucket, k = -1, 0
            for n in range(i, j + 1):
                t = (times[n] - times[i]) * scale
                if scale < 1 and int(t / FRAME_STEP) == bucket:
                    continue
                bucket = int(t / FRAME_STEP)
                data = events[n][2]
                if scale < 1:
                    data = re.sub(f"[{GLYPHS}]", GLYPHS[k % len(GLYPHS)], data)
                    k += 1
                out.append([start + t, "o", data])
            clock = start + short
            last = end
            i = j + 1
            if i < len(events):
                out.append([clock, *events[i][1:]])
                reading = ends_turn(events[i][2])
                last = times[i]
                i += 1
            continue
        # A burst: events written together, adding up to a block of lines.
        j = i
        while (
            j + 1 < len(events) and times[j + 1] - times[j] <= BLOCK_GAP and events[j + 1][1] == "o"
        ):
            j += 1
        burst = "".join(e[2] for e in events[i : j + 1] if e[1] == "o")
        count = new_lines(burst)
        # The rest of the turn's last write, such as the next prompt, comes before the reading.
        settling = reading and gap <= BLOCK_GAP
        if reading and not settling:
            gap = min(max(gap, READ_MIN), READ_MAX)
        elif events[i][1] == "o" and gap > WAIT_KEEP:
            gap = wait_length(gap)
        elif events[i][1] == "o" and i and events[i - 1][1] == "o":
            gap /= TEXT_RATE
        clock += gap + hold
        hold = 0.0
        reading = settling or ends_turn(burst)
        if events[i][1] == "o" and count > screen_lines:
            # hax clears its spinner, closes the block above it, then redraws the spinner: stop
            # once the spinner is back, or the held screen shows an empty live area.
            block, closed = 0, False
            for piece in unfold(burst):
                out.append([clock, "o", piece])
                clock += 1 / LINES_PER_SECOND
                block += 1
                after = piece
                if BLOCK_END in piece:
                    closed, after = True, piece.rsplit(BLOCK_END, 1)[1]
                if closed and re.search(f"[{GLYPHS}]", after):
                    clock += pause_after_block(block)
                    block, closed = 0, False
            hold = pause_after_block(block) if block else 0.0
            last = times[j]
            i = j + 1
            continue
        out.append([clock, *events[i][1:]])
        last = times[i]
        i += 1
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Retime a hax recording for the site's player.")
    parser.add_argument("src", type=Path, help="the recording as made")
    parser.add_argument("dst", type=Path, help="the recording to publish")
    args = parser.parse_args()
    header, events = load(args.src)
    out = retime(header, events)
    write(args.dst, header, out)
    recorded = sum(e[0] for e in events)
    print(f"retime: {recorded:.0f}s -> {out[-1][0]:.0f}s")


if __name__ == "__main__":
    main()
