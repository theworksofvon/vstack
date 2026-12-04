import os
import stat
import time
from types import SimpleNamespace

import pytest
import session
import work

APP = "http://localhost:3000/"


@pytest.fixture
def signed_in(tmp_path, monkeypatch):
    monkeypatch.setattr(work, "ROOT", tmp_path / "cache")
    (tmp_path / "login.txt").write_text(APP)
    (tmp_path / "state.json").write_text("{}")
    renewals = []

    def silent(out, url):
        renewals.append(url)
        (out / "renewed").touch()
        return True

    monkeypatch.setattr(session, "_silent", silent)
    return renewals


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_a_recent_renewal_is_not_repeated(tmp_path, signed_in):
    session.refresh(tmp_path)
    session.refresh(tmp_path)

    assert len(signed_in) == 1


def test_a_saved_recording_does_not_count_as_a_renewal(tmp_path, signed_in):
    session.refresh(tmp_path)
    old = time.time() - session.FRESH - 1
    os.utime(tmp_path / "renewed", (old, old))
    (tmp_path / "state.json").write_text("{}")

    session.refresh(tmp_path)

    assert len(signed_in) == 2


def test_record_stops_when_the_sign_in_ran_out(tmp_path, monkeypatch):
    monkeypatch.setattr(work, "ROOT", tmp_path / "cache")
    (tmp_path / "login.txt").write_text(APP)
    monkeypatch.setattr(session, "_silent", lambda out, url: False)

    with pytest.raises(SystemExit, match="demo login"):
        session.refresh(tmp_path)


def test_only_the_user_can_open_the_profiles(tmp_path, signed_in):
    profile = work.profile(APP)
    profile.mkdir(parents=True)
    profile.chmod(0o755)

    session.refresh(tmp_path)

    assert mode(profile) == 0o700
    assert mode(profile.parent) == 0o700


def test_only_the_user_can_read_the_saved_session(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{}")
    state.chmod(0o644)
    context = SimpleNamespace(storage_state=lambda: {"cookies": [{"name": "sid"}]})

    session.save(context, state)

    assert mode(state) == 0o600
    assert '"sid"' in state.read_text()


class Window:
    """A sign-in window whose page goes through `urls`, 1 per look."""

    def __init__(self, urls):
        self.urls = iter(urls)
        self.url = next(self.urls)

    @property
    def pages(self):
        return [self]

    def look(self, seconds):
        self.url = next(self.urls, self.url)


def test_the_app_still_shown_after_it_settles_is_a_sign_in(monkeypatch):
    window = Window([APP + "home", APP + "home"])
    monkeypatch.setattr(session.time, "sleep", window.look)

    session._wait_for_app(window, APP, time.time() + 0.2)


def test_a_redirect_to_sign_in_after_the_app_shows_is_not(monkeypatch):
    window = Window([APP + "home", APP + "auth/login"])
    monkeypatch.setattr(session.time, "sleep", window.look)

    with pytest.raises(
        SystemExit, match="the window was at http://localhost:3000/auth/login"
    ):
        session._wait_for_app(window, APP, time.time() + 0.2)
