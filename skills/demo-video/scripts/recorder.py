"""The screencast of 1 page: each frame saved with a video clock that can pause
or run fast."""

import base64
import contextlib
import os
import shutil
import time
from pathlib import Path

from camera import Note
from playwright.sync_api import Page
from work import Frame, Take, retire

PAGE = (1600, 900)  # the page, in page pixels
JPEG_QUALITY = 92
STOP_MS = 250  # the last frames arrive within this time after the last poke


class Skip(Exception):
    """Raised by a scene that cannot run; the frames it wrote are discarded.

    An earlier take of the scene stays in `frames/NN`.
    """


class Recorder:
    """Saves screencast frames, and what the later steps need: the clicks and
    keys for sound, the camera notes, the fast-forward spans and the caption.
    """

    def __init__(self, page: Page, out: Path, scale: int):
        self.page = page
        self.out = out
        self.scale = scale
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._frame)
        self.dir: Path | None = None
        self.name = ""
        self._reset()

    @contextlib.contextmanager
    def take(self, name: str):
        """Records the block as the take of scene `name`.

        A take records beside the last good one, and replaces it only when
        the block ends: a block that fails or skips leaves the good one.
        """
        self._start(name)
        try:
            yield
        except Skip as reason:
            print(f"{name}: skipped, {reason}", flush=True)
            self._abandon()
        except BaseException:
            self._abandon()
            raise
        else:
            self._stop()

    def now(self) -> float:
        self._advance()
        return self.clock

    def set_rate(self, rate: float) -> None:
        """1 is real time, 8 is 8 times as fast, 0 pauses."""
        self._advance()
        self.rate = rate
        if rate > 0:
            self.poke()

    def event(self, kind: str) -> None:
        if self.dir is not None and self.rate == 1:
            self.events.append({"t": self.now(), "kind": kind})

    def poke(self) -> None:
        # A still page sends no frame: this changes 4 pixels, so one arrives.
        self.page.evaluate("window.__demo && window.__demo.tick()")

    def _start(self, name: str) -> None:
        self.name = name
        self.dir = self.out / "frames" / f"{name}.take-{os.getpid()}"
        if self.dir.exists():
            shutil.rmtree(self.dir)
        self.dir.mkdir(parents=True)
        self._reset()
        self.last = time.monotonic()
        self.cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": JPEG_QUALITY, "everyNthFrame": 1},
        )
        self.poke()

    def _stop(self) -> None:
        self.poke()
        self.page.wait_for_timeout(STOP_MS)
        self._advance()
        self.cdp.send("Page.stopScreencast")
        take = Take(
            frames=self.frames,
            end=self.clock,
            events=self.events,
            camera=self.camera,
            caption=self.caption,
            size=list(PAGE),
            scale=self.scale,
            fast=self.fast,
            card=self.is_card,
        )
        take.save(self.dir / "manifest.json")
        print(take.summary(self.name), flush=True)
        retire(self.out, self.name)
        self.dir.rename(self.out / "frames" / self.name)
        self.dir = None

    def _abandon(self) -> None:
        with contextlib.suppress(Exception):  # the page can be gone already
            self.cdp.send("Page.stopScreencast")
        shutil.rmtree(self.dir)
        self.dir = None
        if (self.out / "frames" / self.name).exists():
            print(f"{self.name}: kept the earlier take", flush=True)

    def _reset(self) -> None:
        self.frames: list[Frame] = []
        self.events: list[dict] = []
        self.camera: list[Note] = []
        self.fast: list[list[float]] = []
        self.caption: list[str] | None = None
        self.is_card = False
        self.rate = 1.0
        self.clock = 0.0
        self.last: float | None = None

    def _advance(self) -> None:
        now = time.monotonic()
        if self.last is not None and self.rate > 0:
            self.clock += (now - self.last) / self.rate
        self.last = now

    def _frame(self, event: dict) -> None:
        self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        if self.dir is None or self.rate <= 0:
            return
        self._advance()
        name = f"{len(self.frames):06d}.jpg"
        (self.dir / name).write_bytes(base64.b64decode(event["data"]))
        self.frames.append(Frame(name, self.clock))
