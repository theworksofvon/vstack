#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright", "numpy", "soundfile", "pillow", "imageio-ffmpeg"]
# ///
"""Record a narrated demo of a live web app.

  demo.py init <slug>                 make the work folder with a scenes.py to fill in
  demo.py login <slug> <url>          sign in 1 time in a window; the session is saved
  demo.py voices ["a sentence"]       1 sample per Kokoro voice and narrator plugin, to pick 1
  demo.py narrate <slug> [--voice V] [--speed N]   narration/NN.txt -> narration/NN.wav
  demo.py clone <recording or "record"> ["words"]   the user's voice, 1 time; then --voice me
  demo.py record <slug> [scenes]      run scenes.py in a browser, save the frames
  demo.py edit <slug> --mode M        cut dead time: demo (real speed) or product (short)
  demo.py build <slug> [scenes]       frames + narration -> final.mp4 (preview.mp4 for a subset)
  demo.py check <slug>                fail on flashes or on sound and picture that differ
  demo.py study <url or file>         measure another video: length, cuts, pauses, loudness
  demo.py selftest                    run the full flow on a built-in page
  demo.py doctor [url]                what this machine can do, and 1 fix per gap
  demo.py package [file.zip]          the skill as a zip for claude.ai > Skills > Upload

The screen path, when the user's own recorder films the walk-through:
  demo.py mark <slug> <NN or start> ["caption"]   stamp the start of a scene, now
  demo.py finish <slug> <recording> [--offset S]  recording -> frames/NN, then edit, build, check
  demo.py overlay                     the drawn cursor as 1 script for a browser tool's JavaScript

<slug> is a folder name under ${XDG_CACHE_HOME:-~/.cache}/vstack/demo-video/,
or a path. [scenes] is a comma list such as 01,02.
"""

import argparse
import sys
from importlib import import_module
from pathlib import Path

from work import ROOT, folder


def main() -> None:
    args = PARSER.parse_args()
    COMMANDS[args.command](args)


COMMANDS = {
    "init": lambda a: _call("work", "init", _out(a, made=False)),
    "login": lambda a: _call(
        "session", "login", _out(a), _extra(a, "the url of the app")
    ),
    "narrate": lambda a: _call("voice", "narrate", _out(a), a.speed, a.voice),
    "voices": lambda a: _call("voice", "samples", a.slug),
    "clone": lambda a: _call("voice", "save_voice", a.slug, a.extra),
    "record": lambda a: _call(
        "kit", "record", _out(a), _names(a), scale=a.scale, headed=a.headed
    ),
    "edit": lambda a: _call("edit", "edit", _out(a), a.mode),
    "build": lambda a: _call("build", "build", _out(a), _names(a)),
    "check": lambda a: _call("check", "check", _out(a)),
    "study": lambda a: _call("check", "study", _slug(a), ROOT / "study"),
    "selftest": lambda a: _call("skill", "selftest"),
    "doctor": lambda a: _call("doctor", "doctor", a.slug),
    "package": lambda a: _call("skill", "package", a.slug),
    "mark": lambda a: _call(
        "screen", "mark", _out(a), _extra(a, "a scene number, or `start`"), a.more
    ),
    "finish": lambda a: _call(
        "screen",
        "finish",
        _out(a),
        Path(_extra(a, "the path of the screen recording")).expanduser(),
        a.offset,
    ),
    "overlay": lambda a: _call("skill", "overlay"),
}

PARSER = argparse.ArgumentParser(
    description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
)
PARSER.add_argument("command", choices=list(COMMANDS))
PARSER.add_argument("slug", nargs="?")
PARSER.add_argument("extra", nargs="?")
PARSER.add_argument("more", nargs="?")
PARSER.add_argument(
    "--offset",
    type=float,
    help="finish: seconds into the recording at which the first mark falls",
)
PARSER.add_argument("--mode", choices=["demo", "product"], default="demo")
PARSER.add_argument("--speed", type=float, default=1.0, help="narration speed")
PARSER.add_argument(
    "--voice",
    default="af_heart",
    help="a narrator plugin or Kokoro voice from `demo.py voices`, or `me` after `demo.py clone`",
)
PARSER.add_argument(
    "--scale",
    type=int,
    default=2,
    help="device pixels per page pixel: 2 allows 1.67x zoom, 3 allows 2.5x",
)
PARSER.add_argument(
    "--headed", action="store_true", help="show the browser while it records"
)


def _call(module: str, function: str, *args, **kwargs) -> None:
    """Imports a step only when it runs: doctor and narrate work without Playwright."""
    getattr(import_module(module), function)(*args, **kwargs)


def _slug(args: argparse.Namespace) -> str:
    if not args.slug:
        PARSER.error(f"{args.command} needs a slug, a url or a file")
    return args.slug


def _out(args: argparse.Namespace, made: bool = True) -> Path:
    """The work folder that the slug names; `made`: it must exist already."""
    out = folder(_slug(args))
    if made and not out.exists():
        sys.exit(f"{out} does not exist: run `demo.py init {args.slug}` first")
    return out


def _extra(args: argparse.Namespace, what: str) -> str:
    if not args.extra:
        PARSER.error(f"{args.command} needs {what}")
    return args.extra


def _names(args: argparse.Namespace) -> list[str] | None:
    return args.extra.split(",") if args.extra else None


if __name__ == "__main__":
    main()
