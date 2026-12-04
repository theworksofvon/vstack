from pathlib import Path

import kit
import pytest

GOOD = 'from kit import scene\n\n@scene("01")\ndef first(d):\n    pass\n'


@pytest.fixture
def out(tmp_path):
    (tmp_path / "scenes.py").write_text(GOOD)
    (tmp_path / "scene_02.py").write_text("this is not python\n")
    return tmp_path


def test_a_broken_scene_file_does_not_stop_the_others(out):
    scenes, broken = kit.load(out / "scenes.py")

    assert list(scenes) == ["01"]
    assert [p.name for p in broken] == ["scene_02.py"]


def test_a_full_record_stops_on_a_broken_scene_file(out):
    with pytest.raises(SystemExit, match="scene_02.py"):
        kit.record(out, None, scale=1)


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        if not Path(p.chromium.executable_path).exists():
            pytest.skip("Chromium is not downloaded")


SCENES = """from kit import scene

@scene("01")
def first(d):
    d.page.set_content("<p>one</p>")

@scene("02")
def broken(d):
    d.page.set_content("<p>two</p>")
    raise RuntimeError("the button is gone")

@scene("03")
def third(d):
    d.page.set_content("<p>three</p>")
"""


def test_each_scene_that_ran_gets_a_shot_and_the_others_keep_theirs(tmp_path, chromium):
    (tmp_path / "scenes.py").write_text(SCENES)
    (tmp_path / "shots").mkdir()
    (tmp_path / "shots" / "03.png").write_bytes(b"the good shot")

    with pytest.raises(RuntimeError, match="the button is gone"):
        kit.record(tmp_path, ["01", "02", "03"], scale=1)

    for ran in ["01", "02"]:
        assert (tmp_path / "shots" / f"{ran}.png").read_bytes().startswith(b"\x89PNG")
    assert (tmp_path / "shots" / "03.png").read_bytes() == b"the good shot"


def test_a_record_with_no_scene_takes_no_shot(tmp_path, chromium):
    (tmp_path / "scenes.py").write_text("")

    kit.record(tmp_path, None, scale=1)

    assert not (tmp_path / "shots").exists()
