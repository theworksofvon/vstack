"""What this machine can do, and the path to take: record or screen.

record: this machine drives a browser on the app (Claude Code).
screen: the user's own screen recorder films; this machine finishes the
video (a claude.ai or Cowork sandbox, or a native app).
"""

import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

TIMEOUT = 10  # seconds the app gets to answer


def doctor(url: str | None) -> None:
    """Prints 1 line per tool, then the path; exits when no path works."""
    video = _ffmpeg()
    browser = _chromium()
    reach = _app(url) if url else True
    pip = "through pip: the first `narrate` installs it"
    _line("kokoro", True, "through uv" if shutil.which("uv") else pip)
    from clone import SAMPLE, apple_silicon
    from voice import NARRATORS, narrators

    mac = apple_silicon()
    saved = mac and SAMPLE.exists()
    if saved:
        detail = "saved: `narrate --voice me`"
    elif mac:
        detail = "`demo clone` saves it"
    else:
        detail = "needs a Mac with Apple silicon and Claude Code"
    _line("your voice", saved, detail)
    found = narrators()
    _line("plugins", bool(found), ", ".join(found) or f"no narrator in {NARRATORS}")
    _line("say", bool(shutil.which("say")), "the narrator when Kokoro fails")
    if not video:
        sys.exit("path: none. Install ffmpeg, or `pip install imageio-ffmpeg`")
    if not browser:
        print("path: screen (read SCREEN.md)")
    elif reach:
        print("path: record")
    else:
        sys.exit("path: record, once the app answers: start it")


def _line(name: str, ok: bool, detail: str) -> bool:
    print(f"{'ok  ' if ok else 'no  '}  {name:<9} {detail}")
    return ok


def _ffmpeg() -> bool:
    try:
        from media import ffmpeg

        return _line("ffmpeg", True, ffmpeg())
    except SystemExit as error:
        return _line("ffmpeg", False, f"{error}")


def _chromium() -> bool:
    """True when Playwright loads: `record` downloads Chromium, about 150 MB."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            path = Path(p.chromium.executable_path)
    except Exception as error:  # noqa: BLE001 - any failure here is a "no" line
        return _line("chromium", False, f"playwright did not load: {error}")
    found = path.exists()
    detail = str(path) if found else "not downloaded: the first `record` does it"
    _line("chromium", found, detail)
    return True


def _app(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as answer:
            return _line("app", True, f"{url} answered {answer.status}")
    except urllib.error.HTTPError as error:
        return _line("app", True, f"{url} answered {error.code}: sign in with `login`")
    except Exception as error:  # noqa: BLE001 - any failure here is a "no" line
        return _line("app", False, f"{url} did not answer: {error}")
