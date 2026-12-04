"""The scene API and the recording: drives a real browser through scenes.

A scenes file imports `scene`, `card` and `skip` from here. `demo.py record`
loads that file and runs it.

Times are "video time": `d.cut()` removes a wait from the video, and
`d.fast_forward()` divides it. The page is never scaled: `d.focus()` only
writes a camera note, and the build step crops the frames.
"""

import contextlib
import html
import importlib.util
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from camera import Note, aim, wide
from playwright.sync_api import Locator, Page, sync_playwright
from recorder import PAGE, Recorder, Skip
from session import launch, refresh, save

HERE = Path(__file__).parent
# How far the pointer goes from the centre of a zoomed view, as a part of its
# half width and half height, before the camera pans after it.
EDGE = (0.62, 0.55)
# An element that still moves after 25 looks, 110 ms apart (2.75 s), is used as is.
SETTLE_TRIES, SETTLE_MS = 25, 110
SETTLE_PX = 0.5  # a box that moves less than this between 2 looks has stopped
FRAME_HEIGHT = 87  # pixels the browser window's frame takes above the page
FAST_WAITS = 4  # a wait inside `fast_forward` is 4 times shorter
FAST_GLIDE_MS, FAST_KEY_MS = 150, 20  # the cursor glide and key delay inside it
GLIDE_SLACK_MS = 60  # the cursor glide ends this long after its own `ms`
SCROLL_WAIT = 0.3  # seconds a smooth scroll gets before the target settles
PAN_SECONDS = 0.7  # the camera's pan after a pointer near the view's edge
END_WIDE, END_HOLD = 0.7, 0.9  # seconds: a scene ends with the camera wide, held
CARD_LOAD_MS = 400  # the card page's fonts load before its take starts


@dataclass(frozen=True)
class Scene:
    run: Callable[["Demo"], None]
    caption: str | None


@dataclass(frozen=True)
class Card:
    title: str  # can hold <em> for the accent colour
    sub: str
    kicker: str
    seconds: float


SCENES: dict[str, Scene | Card] = {}


def skip(reason: str) -> None:
    raise Skip(reason)


def scene(name: str, caption: str | None = None):
    """Registers a scene. `caption` shows for the first seconds of the scene."""

    def register(run):
        SCENES[name] = Scene(run, caption)
        return run

    return register


def card(
    name: str, title: str, sub: str = "", kicker: str = "", seconds: float = 6.0
) -> None:
    """Registers a title card. `title` can hold <em> for the accent colour."""
    SCENES[name] = Card(title, sub, kicker, seconds)


def load(scenes_file: Path) -> tuple[dict[str, Scene | Card], list[Path]]:
    """The scenes that registered, and the files that failed to load.

    scenes.py, then each scene_NN.py beside it: 1 file per scene lets 1
    agent own it, so an error in another agent's file only skips that file.
    """
    SCENES.clear()
    sys.path.insert(0, str(scenes_file.parent))
    files = [scenes_file, *sorted(scenes_file.parent.glob("scene_*.py"))]
    broken = [path for path in files if path.exists() and not _import(path)]
    return dict(SCENES), broken


def record(
    out: Path, names: list[str] | None, scale: int, headed: bool = False
) -> None:
    """Records the scenes of `out/scenes.py`, in the order of `names`.

    The page as each scene left it, failed or not, goes to `shots/NN.png`.
    """
    scenes, broken = load(out / "scenes.py")
    names = _chosen(scenes, broken, names)
    (out / "scenes.json").write_text(json.dumps(sorted(scenes)))
    refresh(out)
    state = out / "state.json"
    # The step number of each scene in its caption: cards do not count.
    steps = [name for name in sorted(scenes) if isinstance(scenes[name], Scene)]
    numbers = {name: index + 1 for index, name in enumerate(steps)}
    with sync_playwright() as p:
        browser = launch(
            p.chromium.launch,
            channel="chromium",
            headless=not headed,
            args=[
                f"--force-device-scale-factor={scale}",
                f"--window-size={PAGE[0]},{PAGE[1] + FRAME_HEIGHT}",
                "--hide-scrollbars",
            ],
        )
        context = browser.new_context(
            storage_state=str(state) if state.exists() else None, no_viewport=True
        )
        context.add_init_script(path=str(HERE / "overlay.js"))
        page = context.new_page()
        demo = Demo(page, Recorder(page, out, scale))
        try:
            for name in names:
                try:
                    _run(demo, name, scenes[name], numbers.get(name))
                finally:
                    demo.shot(name)
        finally:
            if state.exists():
                save(context, state)
            browser.close()


class Demo:
    """What a scene calls. `d.page` is the Playwright page for anything else."""

    def __init__(self, page: Page, rec: Recorder):
        self.page = page
        self.rec = rec
        self.fast = False
        self.cam = wide(PAGE)

    # --- pacing ---

    def goto(self, url: str) -> None:
        self.page.goto(url)
        self.page.wait_for_load_state("networkidle")

    def wait(self, seconds: float) -> None:
        self.page.wait_for_timeout(
            int(seconds * 1000 / (FAST_WAITS if self.fast else 1))
        )

    def until(self, mark: float) -> None:
        """Holds until the scene's video clock reaches `mark` seconds."""
        now = self.rec.now()
        if now < mark:
            self.page.wait_for_timeout(int((mark - now) * 1000))

    @contextlib.contextmanager
    def cut(self):
        """The time inside this block is not in the video: a load, a long job."""
        self.rec.set_rate(0)
        try:
            yield
        finally:
            self.rec.set_rate(1)

    @contextlib.contextmanager
    def fast_forward(self, label: str, rate: float = 10):
        """The block plays `rate` times as fast, with `label` shown as a badge."""
        self.wide(0.6)
        self.page.evaluate("(t) => __demo.speed(t)", label)
        self.wait(0.4)
        start = self.rec.now()
        self.rec.set_rate(rate)
        self.fast = True
        try:
            yield
        finally:
            self.fast = False
            self.rec.set_rate(1)
            self.rec.fast.append([start, self.rec.now()])
            self.page.evaluate("__demo.speed(null)")

    # --- camera: notes for the build step, the page does not change ---

    def focus(
        self,
        target: Locator,
        zoom: float = 1.4,
        seconds: float = 0.8,
        dx: float = 0.5,
        dy: float = 0.5,
    ) -> None:
        """Moves the camera in on `target`. `zoom` stops at the sharpness limit."""
        if self.fast or not target.count():
            return
        self.settle(target)
        box = target.bounding_box()
        if box:
            self._camera(*_spot(box, dx, dy), zoom, seconds)

    def wide(self, seconds: float = 0.8) -> None:
        self._camera(*wide(PAGE), seconds)

    # --- overlay ---

    def notice(self, title: str | None, detail: str | None = None) -> None:
        if title:
            self.wide(0.6)
        self.page.evaluate("([t, d]) => __demo.notice(t, d)", [title, detail])

    def ring(
        self,
        target: Locator,
        label: str | None = None,
        hold: float = 1.6,
        below: bool = False,
        zoom: float | None = None,
    ) -> None:
        """Draws a ring with `label` round `target`, for `hold` seconds."""
        if not target.count():
            print("ring skipped:", label, flush=True)
            return
        self.settle(target)
        if zoom:
            self.focus(target, zoom)
            self.wait(0.5)
        box = target.bounding_box()
        if not box:
            return
        self.page.evaluate("([r, l, b]) => __demo.ring(r, l, b)", [box, label, below])
        self.wait(hold)
        self.page.evaluate("__demo.clearRings()")
        self.wait(0.3)

    # --- pointer ---

    def show(self, target: Locator) -> None:
        """Scrolls `target` into the middle of its scroll container, smoothly."""
        if not target.evaluate("(el) => __demo.show(el)"):
            self.wait(SCROLL_WAIT)
        self.settle(target)

    def settle(self, target: Locator) -> None:
        """Waits until `target` stops moving: a scroll, or a panel that opens."""
        last = None
        for _ in range(SETTLE_TRIES):
            box = target.bounding_box()
            if (
                box
                and last
                and abs(box["y"] - last["y"]) < SETTLE_PX
                and abs(box["x"] - last["x"]) < SETTLE_PX
            ):
                return
            last = box
            self.page.wait_for_timeout(SETTLE_MS)

    def point(self, target: Locator, ms: int = 600, dx: float = 0.5, dy: float = 0.5):
        self.show(target)
        box = target.bounding_box()
        assert box, "target has no box"
        x, y = _spot(box, dx, dy)
        ms = FAST_GLIDE_MS if self.fast else ms
        self._follow(x, y)
        self.page.evaluate("([x, y, ms]) => __demo.move(x, y, ms)", [x, y, ms])
        self.page.wait_for_timeout(ms + GLIDE_SLACK_MS)
        self.page.mouse.move(x, y)
        return x, y

    def click(
        self, target: Locator, before: float = 0.25, after: float = 0.6, **where
    ) -> None:
        x, y = self.point(target, **where)
        self.wait(before)
        self.page.evaluate("([x, y]) => __demo.ripple(x, y)", [x, y])
        self.rec.event("click")
        self.page.mouse.click(x, y)
        self.wait(after)

    def type(self, text: str, delay: int = 85) -> None:
        """Types into the element that has the keyboard focus."""
        if self.fast:
            self.page.keyboard.type(text, delay=FAST_KEY_MS)
            return
        for char in text:
            self.page.keyboard.type(char)
            if char != " ":
                self.rec.event("key")
            self.page.wait_for_timeout(delay)

    def shot(self, name: str) -> None:
        (self.rec.out / "shots").mkdir(exist_ok=True)
        self.page.screenshot(path=str(self.rec.out / "shots" / f"{name}.png"))

    def _camera(self, cx: float, cy: float, zoom: float, seconds: float) -> None:
        cx, cy, zoom = aim(cx, cy, zoom, PAGE, self.rec.scale)
        if (cx, cy, zoom) == self.cam:
            return
        self.cam = (cx, cy, zoom)
        self.rec.camera.append(Note(self.rec.now(), cx, cy, zoom, seconds))

    def _follow(self, x: float, y: float) -> None:
        cx, cy, zoom = self.cam
        if zoom == 1 or self.fast:
            return
        half_w, half_h = PAGE[0] / zoom / 2, PAGE[1] / zoom / 2
        if abs(x - cx) > half_w * EDGE[0] or abs(y - cy) > half_h * EDGE[1]:
            self._camera(x, y, zoom, PAN_SECONDS)


def _spot(box: dict, dx: float, dy: float) -> tuple[float, float]:
    return box["x"] + box["width"] * dx, box["y"] + box["height"] * dy


def _run(d: Demo, name: str, spec: Scene | Card, number: int | None) -> None:
    if isinstance(spec, Card):
        d.page.goto(_card_page(d.rec.out, name, spec).as_uri())
        d.page.evaluate("__demo.move(-200, -200, 0)")
        d.page.wait_for_timeout(CARD_LOAD_MS)
        with d.rec.take(name):
            d.rec.is_card = True
            d.page.evaluate("document.body.classList.add('go')")
            d.page.wait_for_timeout(int(spec.seconds * 1000))
        return
    d.cam = wide(PAGE)
    with d.rec.take(name):
        if spec.caption:
            d.rec.caption = [str(number), spec.caption]
        spec.run(d)
        d.wide(END_WIDE)
        d.wait(END_HOLD)


def _card_page(out: Path, name: str, card: Card) -> Path:
    """Writes `cards/<name>.html` in the work folder, which `record` films; its path."""
    parts = [
        '<!doctype html><meta charset="utf-8">',
        f"<style>{(HERE / 'card.css').read_text()}</style>",
        '<div class="grid"></div>',
    ]
    line = '<div class="{} a" style="--d:{}">{}</div>'
    if card.kicker:
        parts.append(line.format("kicker", ".1s", html.escape(card.kicker)))
    parts.append(f'<h1 class="a" style="--d:.35s">{card.title}</h1>')
    if card.sub:
        parts.append(line.format("sub", "1.3s", html.escape(card.sub)))
    path = out / "cards" / f"{name}.html"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(parts))
    return path


def _chosen(
    scenes: dict[str, Scene | Card], broken: list[Path], names: list[str] | None
) -> list[str]:
    """The scenes to record: `names`, or every scene when no file is broken."""
    if not names and broken:
        sys.exit(
            f"{[p.name for p in broken]} did not load: fix them, or name the scenes to record"
        )
    names = names or sorted(scenes)
    missing = [n for n in names if n not in scenes]
    if missing:
        sys.exit(f"no scene named {missing}; the scene files have {sorted(scenes)}")
    return names


def _import(path: Path) -> bool:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as error:  # noqa: BLE001 - a scene file can raise anything
        print(f"{path.name}: not loaded, {type(error).__name__}: {error}", flush=True)
        return False
    return True
