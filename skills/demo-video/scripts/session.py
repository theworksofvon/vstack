"""Chromium through Playwright: the sign-in, 1 browser profile per app, and the
session each recording loads.

1 browser profile per app keeps the identity provider's own cookie, which
lasts weeks; the app's session is shorter. So a sign-in first runs without
a window, and asks the user only when that fails. `state.json` and the
profiles hold session cookies, so only the user can read them.
"""

import contextlib
import errno
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, sync_playwright
from work import profile

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

# A session renewed this recently is still good: 5 min, a guess that covers
# the start of every scene agent in 1 parallel round.
FRESH = 300
SIGN_IN = 20 * 60  # seconds the sign-in window waits for the user
SETTLE = 2  # seconds the app gets to finish its redirects before it counts as shown
PRIVATE_FILE, PRIVATE_DIR = 0o600, 0o700
SIGN_IN_PATHS = ("/auth", "/login", "/callback", "/signin", "/sign-in")


def login(out: Path, url: str) -> None:
    (out / "login.txt").write_text(url)
    with _turn(profile(url)):
        if _silent(out, url):
            print("signed in without a window:", out / "state.json", flush=True)
            return
        _window(out, url)


def refresh(out: Path) -> None:
    """Renews the session before a recording, without a window, when it can.

    Scene agents record at the same time and share 1 profile per app, which
    only 1 browser can open. So they take turns, and an agent skips the
    renewal when another one renewed the session in the last FRESH seconds.
    A recording also saves state.json, so the renewal time is kept apart, in
    `renewed`, which only a sign-in writes.
    """
    saved = out / "login.txt"
    if not saved.exists():
        return
    url = saved.read_text().strip()
    renewed = out / "renewed"
    with _turn(profile(url)):
        if renewed.exists() and time.time() - renewed.stat().st_mtime < FRESH:
            return
        if not _silent(out, url):
            sys.exit("the saved sign-in ran out: run `demo login` to sign in again")


def save(context: BrowserContext, state: Path) -> None:
    """Writes the session in 1 step, so a recording that reads it at the same
    time never gets half a file."""
    saved = json.dumps(context.storage_state())
    fresh = state.with_name(f"state.{os.getpid()}.json")
    fresh.unlink(missing_ok=True)
    fresh.touch(mode=PRIVATE_FILE)
    fresh.write_text(saved)
    fresh.replace(state)


def launch(start, *args, **kwargs):
    """Calls a Playwright launch function. The first run on a machine downloads
    Chromium, about 150 MB."""
    try:
        return start(*args, **kwargs)
    except Exception as error:
        if "Executable doesn't exist" not in str(error):
            raise
        print("first run: downloading Chromium for Playwright", flush=True)
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"], check=True
        )
        return start(*args, **kwargs)


def _window(out: Path, url: str) -> None:
    with sync_playwright() as p:
        context = launch(
            p.chromium.launch_persistent_context,
            str(profile(url)),
            channel="chromium",
            headless=False,
            viewport={"width": 1100, "height": 800},
        )
        # The user has their own Chrome open too: name this window.
        context.add_init_script(
            "addEventListener('DOMContentLoaded', () => "
            "{ document.title = 'SIGN IN HERE (demo-video) · ' + document.title })"
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(url)
        # The window opens behind the Claude app: bring it to the front on macOS.
        if shutil.which("osascript"):
            front = 'tell application "Google Chrome for Testing" to activate'
            subprocess.run(["osascript", "-e", front], check=False)
        print(
            "sign in in the window titled SIGN IN HERE; it closes when the app shows",
            flush=True,
        )
        try:
            _wait_for_app(context, url, time.time() + SIGN_IN)
            _renew(context, out)
        finally:
            context.close()
    print("signed in:", out / "state.json", flush=True)


def _wait_for_app(context: BrowserContext, url: str, deadline: float) -> None:
    """Waits until a page of `context` shows the app; exits at the deadline."""
    seen = None
    while time.time() < deadline:
        where = " ".join(page.url.split("?")[0] for page in context.pages)
        if where != seen:
            print("  at", where, flush=True)
            if "/consent" in where:
                print(
                    "  the window asks to authorize the app: click Accept", flush=True
                )
            seen = where
        if _shows_app(context, url):
            time.sleep(SETTLE)
            # A redirect back to the sign-in page in that time is no sign-in.
            if _shows_app(context, url):
                return
        time.sleep(1)
    sys.exit(f"no sign-in before the deadline; the window was at {seen}")


def _silent(out: Path, url: str) -> bool:
    """Opens the app's profile without a window; True when the app shows."""
    try:
        with sync_playwright() as p:
            context = launch(
                p.chromium.launch_persistent_context,
                str(profile(url)),
                channel="chromium",
                headless=True,
            )
            page = context.new_page()
            page.goto(url, wait_until="networkidle", timeout=45_000)
            inside = _in_app(page.url, url)
            if inside:
                _renew(context, out)
            context.close()
            return inside
    except Exception as error:  # noqa: BLE001 - a profile in use, a timeout
        print(f"no sign-in without a window: {str(error).splitlines()[0]}", flush=True)
        return False


@contextlib.contextmanager
def _turn(folder: Path):
    _private_dir(folder.parent)
    _private_dir(folder)
    with (folder.parent / f"{folder.name}.lock").open("w") as lock:
        _lock(lock.fileno())
        try:
            yield
        finally:
            _unlock(lock.fileno())


def _lock(descriptor: int) -> None:
    if fcntl:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        return
    # msvcrt's blocking lock gives up after 10 s, and a sign-in can take minutes.
    os.lseek(descriptor, 0, os.SEEK_SET)
    while True:
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            return
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EDEADLK):
                raise
            time.sleep(1)


def _unlock(descriptor: int) -> None:
    if fcntl:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return
    os.lseek(descriptor, 0, os.SEEK_SET)
    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)


def _private_dir(path: Path) -> None:
    path.mkdir(mode=PRIVATE_DIR, parents=True, exist_ok=True)
    path.chmod(PRIVATE_DIR)


def _renew(context: BrowserContext, out: Path) -> None:
    save(context, out / "state.json")
    (out / "renewed").touch()


def _shows_app(context: BrowserContext, url: str) -> bool:
    return any(_in_app(page.url, url) for page in context.pages)


def _in_app(page_url: str, url: str) -> bool:
    page, app = urlsplit(page_url), urlsplit(url)
    same_site = (page.scheme, page.netloc) == (app.scheme, app.netloc)
    return same_site and not page.path.startswith(SIGN_IN_PATHS)
