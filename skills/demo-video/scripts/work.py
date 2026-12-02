"""The work folder of 1 video, and where each step keeps its files.

<slug>/scenes.py, scene_NN.py   the scenes that `record` runs
<slug>/scenes.json              the scene list of the last record or finish
<slug>/narration/NN.*           the narration of each scene
<slug>/frames/NN/               the take of each scene: manifest.json, cut.json
<slug>/frames-old/              the last OLD_TAKES takes of each scene that a newer one replaced
<slug>/shots/NN.png             the page as each scene of the last `record` left it
profiles/<host>/                the browser sign-in of 1 app, for every demo of it
"""

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from camera import Note
from media import seconds

CACHE = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
ROOT = Path(CACHE) / "vstack" / "demo-video"
CONFIG = Path.home() / ".config" / "demo-video"  # the user's voice and narrators
ROOM = 0.8  # seconds of picture a scene keeps over its narration
SOUNDS = {".wav", ".aiff", ".mp3", ".m4a"}
OLD_TAKES = 3  # the replaced takes of each scene that `frames-old/` keeps


class Frame(NamedTuple):
    """1 saved frame: its file name, and its time in video seconds."""

    name: str
    t: float


@dataclass(frozen=True)
class Take:
    """1 recorded scene, as `frames/NN/manifest.json` and the edit's `cut.json`
    hold it. Times are video seconds."""

    frames: list[Frame]
    end: float
    events: list[dict]  # {"t", "kind"}: a click or key sound
    camera: list[Note]
    caption: list[str] | None  # [step, text]
    size: list[int]  # the page, in page pixels
    scale: float  # frame pixels per page pixel
    # [start, end] of each fast-forward span
    fast: list[list[float]] = field(default_factory=list)
    card: bool = False
    source: str = "record"  # or "screen"

    @classmethod
    def load(cls, path: Path) -> "Take":
        data = json.loads(path.read_text())
        data["frames"] = [Frame(*f) for f in data["frames"]]
        data["camera"] = [Note(**n) for n in data["camera"]]
        return cls(**data)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self)))

    def summary(self, name: str) -> str:
        return (
            f"{name}: {len(self.frames)} frames, {self.end:.1f} s, "
            f"{len(self.events)} sounds, {len(self.camera)} camera moves"
        )


def init(out: Path) -> None:
    (out / "narration").mkdir(parents=True, exist_ok=True)
    scenes = out / "scenes.py"
    if not scenes.exists():
        shutil.copy(Path(__file__).parent / "scenes_template.py", scenes)
    print(out)


def folder(slug: str) -> Path:
    path = Path(slug).expanduser() if "/" in slug else ROOT / slug
    return path.resolve()


def profile(url: str) -> Path:
    """The browser profile of 1 app, shared by every demo of it."""
    return ROOT / "profiles" / urlsplit(url).netloc.replace(":", "-")


def takes(out: Path) -> list[str]:
    """The scenes of the video that have a take, in order.

    `record` and `finish` write the scene list to `scenes.json`. A frames
    folder of a scene that the list does not name is an old take, and is
    left out. Without the list, every folder with a manifest counts.
    """
    found, names = _found(out), _listed(out)
    if names is None:
        return found
    for name in sorted(set(found) - set(names)):
        print(f"{name}: not in the scene list, left out (an old take)", flush=True)
    return [n for n in names if n in found]


def untaken(out: Path) -> list[str]:
    found = set(_found(out))
    return [n for n in _listed(out) or [] if n not in found]


def retire(out: Path, name: str) -> None:
    take = out / "frames" / name
    if not take.exists():
        return
    old = out / "frames-old"
    old.mkdir(parents=True, exist_ok=True)
    take.rename(old / f"{name}-{time.time_ns()}")
    prune([p for p in old.iterdir() if p.name.rpartition("-")[0] == name], OLD_TAKES)


def prune(folders: list[Path], keep: int) -> None:
    """Deletes all but the `keep` newest of `folders`, each named `<name>-<time>`."""
    newest = sorted(folders, key=lambda p: int(p.name.rpartition("-")[2]), reverse=True)
    for path in newest[keep:]:
        shutil.rmtree(path)


def manifest(take: Path) -> Take:
    """The take as the edit left it, or as recorded when there was no edit."""
    cut = take / "cut.json"
    return Take.load(cut if cut.exists() else take / "manifest.json")


def narration(out: Path, scene: str) -> Path | None:
    """The newest sound file of the scene: an older take from another narrator loses."""
    found = [p for p in (out / "narration").glob(f"{scene}.*") if p.suffix in SOUNDS]
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


def target_length(out: Path, scene: str) -> float | None:
    """The seconds of picture that hold the scene's narration, with ROOM; None without one."""
    voice = narration(out, scene)
    return seconds(voice) + ROOM if voice else None


def _found(out: Path) -> list[str]:
    return sorted(p.parent.name for p in (out / "frames").glob("*/manifest.json"))


def _listed(out: Path) -> list[str] | None:
    listed = out / "scenes.json"
    return json.loads(listed.read_text()) if listed.exists() else None
