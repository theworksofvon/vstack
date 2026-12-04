"""The edit: shortens still time and removes flashes. It changes times only.

Reads each scene's `manifest.json` (the recording, never changed) and writes
`cut.json` beside it, which the build step prefers.

A 0.25 s window is still when no frame in it differs from the frame before
it by more than a text caret. A still run shows for a moment, then plays at
`idle` times the speed. A window of only key presses plays at `typing` times
the speed. The rest plays at `pace`.
"""

import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from PIL import Image
from work import ROOM, Frame, Take, takes, target_length

WINDOW = 0.25
MOVE_LOOK = (400, 225)  # the size each frame is compared at for motion
LUMA_LOOK = (160, 90)  # the size each frame is measured at for brightness
MOVE_DIFF = 24  # a pixel that changes by more than 24 of 255 has changed
MOVE_PIXELS = 6  # changed pixels, of MOVE_LOOK, that make a frame count as motion
DIM_STEP = 25  # a brightness drop of 25 in 255 dims the page: a dialog opens
DIM_RUN = 0.6  # seconds: a dim run shorter than this is a flash
MOVE_SHORTEST = 0.05  # seconds: the shortest camera move after a speed-up
LONG_FAST = 4  # seconds: a longer fast-forward is cut short in product mode
FAST_LEAD, FAST_TAIL = 2.2, 1.6  # seconds of a cut-short fast-forward that stay
# Seconds of video a still screen shows at `pace` before it speeds up.
STILL_SHOWN = 0.75
FIT_STEPS = 24  # each halves the pace range: 24 leave it under 1e-6


@dataclass(frozen=True)
class Mode:
    pace: tuple[float, float]  # the slowest and fastest speed of the action
    typing: float
    idle: float
    trim_fast: bool


# demo: real speed, only the dead time goes. product: as short as the narration allows.
MODES = {
    "demo": Mode(pace=(1.0, 1.0), typing=2.0, idle=4.0, trim_fast=False),
    "product": Mode(pace=(1.0, 2.6), typing=3.0, idle=8.0, trim_fast=True),
}


def edit(out: Path, mode: str) -> None:
    rules = MODES[mode]
    for folder in (out / "frames" / name for name in takes(out)):
        take = Take.load(folder / "manifest.json")
        if take.card:
            (folder / "cut.json").unlink(missing_ok=True)
            continue
        motion = _moving(folder, take)
        before = take.end
        if rules.trim_fast:
            take = _trim_fast(take)
        target = target_length(out, folder.name)
        # A screen recording comes paced from `finish`: its pauses already fit the narration.
        pace, done = 1.0, take
        if take.source != "screen":
            pace, done = _fit(take, motion, rules, target or 0.0)
        done, flashes = _deflash(folder, done)
        done.save(folder / "cut.json")
        print(
            f"{folder.name}: {before:.1f} s -> {done.end:.1f} s, action at {pace:.2f}x, "
            f"narration {target - ROOM if target else 0:.1f} s, {flashes} flash frames dropped",
            flush=True,
        )


def small(path: Path, size: tuple[int, int]) -> np.ndarray:
    """The frame in grey at `size`, as signed pixels so a difference can go below 0."""
    with Image.open(path) as image:
        image.draft("L", size)
        return np.asarray(image.convert("L").resize(size), dtype=np.int16)


def _trim_fast(take: Take) -> Take:
    for a, b in sorted(take.fast, reverse=True):
        if b - a > LONG_FAST:
            take = _cut(take, a + FAST_LEAD, b - FAST_TAIL)
    return take


def _cached(path: Path, names: list[str], measure) -> dict:
    """The measurement of each frame in `names`: from `path`, else `measure()` saved there."""
    known = json.loads(path.read_text()) if path.exists() else {}
    if any(name not in known for name in names):
        known.update(measure())
        path.write_text(json.dumps(known))
    return known


def _moving(folder: Path, take: Take) -> set[str]:
    names = [frame.name for frame in take.frames]
    known = _cached(folder / "moving.json", names, lambda: _motion(folder, names))
    return {name for name in names if known[name]}


def _motion(folder: Path, names: list[str]) -> dict[str, bool]:
    found, last = {}, None
    for name in names:
        image = small(folder / name, MOVE_LOOK)
        found[name] = bool(
            last is not None and (np.abs(image - last) > MOVE_DIFF).sum() >= MOVE_PIXELS
        )
        last = image
    return found


def _brightness(path: Path) -> float:
    """The mean brightness of the frame, 0 to 255."""
    with Image.open(path) as image:
        image.draft("L", LUMA_LOOK)
        return float(np.asarray(image.convert("L")).mean())


def _deflash(folder: Path, take: Take) -> tuple[Take, int]:
    """Drops each dim run shorter than DIM_RUN seconds, so the frame before it holds.

    A dialog that opens and closes at high speed dims the page and brightens
    it again: several in 1 second is a strobe.
    """
    frames = take.frames
    names = [frame.name for frame in frames]
    level = _cached(
        folder / "luma.json", names, lambda: {n: _brightness(folder / n) for n in names}
    )
    drop, start = set(), None
    for i in range(1, len(frames)):
        change = level[frames[i].name] - level[frames[i - 1].name]
        if change < -DIM_STEP and start is None:
            start = i
        elif change > DIM_STEP and start is not None:
            if frames[i].t - frames[start].t < DIM_RUN:
                drop.update(range(start, i))
            start = None
    kept = [f for i, f in enumerate(frames) if i not in drop]
    return replace(take, frames=kept), len(drop)


def _speeds(
    take: Take, motion: set[str], idle: float, pace: float, typing: float
) -> list[float]:
    keep = STILL_SHOWN * pace
    busy, keys, others = _activity(take, motion)
    count = len(busy)
    out, still = [], 0.0
    for i in range(count):
        if not others[i] and not keys[i] and not busy[i]:
            still += WINDOW
            out.append(idle if still > keep else pace)
            continue
        still = 0.0
        out.append(typing if keys[i] and not others[i] else pace)
    # A fast-forward span already shows its own speed on the screen.
    for a, b in take.fast:
        for i in range(_window(a, count), _window(b, count) + 1):
            out[i] = 1.0
    return out


def _activity(take: Take, motion: set[str]) -> tuple[list[bool], list[int], list[int]]:
    """Per window: whether a frame moved, the key presses, and the other actions."""
    count = int(take.end / WINDOW) + 1
    busy, keys, others = [False] * count, [0] * count, [0] * count
    for frame in take.frames:
        busy[_window(frame.t, count)] |= frame.name in motion
    for e in take.events:
        (keys if e["kind"] == "key" else others)[_window(e["t"], count)] += 1
    for note in take.camera:
        for i in range(_window(note.t, count), _window(note.t + note.d, count) + 1):
            others[i] += 1
    return busy, keys, others


def _window(t: float, count: int) -> int:
    return min(int(t / WINDOW), count - 1)


def _warp(take: Take, factor: list[float]) -> Take:
    starts, total = [], 0.0
    for f in factor:
        starts.append(total)
        total += WINDOW / f

    def to(t: float) -> float:
        i = _window(t, len(factor))
        return starts[i] + (t - i * WINDOW) / factor[i]

    return replace(
        take,
        frames=[Frame(f.name, to(f.t)) for f in take.frames],
        events=[{**e, "t": to(e["t"])} for e in take.events],
        camera=[
            replace(k, t=to(k.t), d=max(to(k.t + k.d) - to(k.t), MOVE_SHORTEST))
            for k in take.camera
        ],
        end=to(take.end),
    )


def _cut(take: Take, a: float, b: float) -> Take:
    """Removes the seconds a to b: a jump cut."""

    def shift(t: float) -> float:
        return t - (b - a) if t >= b else t

    return replace(
        take,
        frames=[Frame(f.name, shift(f.t)) for f in take.frames if not a <= f.t < b],
        events=[{**e, "t": shift(e["t"])} for e in take.events if not a <= e["t"] < b],
        camera=[replace(k, t=shift(k.t)) for k in take.camera if not a <= k.t < b],
        fast=[[shift(x), shift(y)] for x, y in take.fast],
        end=shift(take.end),
    )


def _fit(
    take: Take, motion: set[str], rules: Mode, target: float
) -> tuple[float, Take]:
    """The pace in the mode's range at which the take lasts `target` seconds."""
    low, high = rules.pace
    for _ in range(FIT_STEPS):
        pace = (low + high) / 2
        typing = max(rules.typing, pace * 2)
        done = _warp(take, _speeds(take, motion, rules.idle, pace, typing))
        low, high = (pace, high) if done.end > target else (low, pace)
    return pace, done
