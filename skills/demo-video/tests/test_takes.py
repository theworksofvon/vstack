import json

import numpy as np
import pytest
import soundfile as sf
import work
from work import ROOM, Take, takes, target_length, untaken


def take(out, name):
    (out / "frames" / name).mkdir(parents=True)
    (out / "frames" / name / "manifest.json").write_text("{}")


def test_an_old_take_is_reported_once(tmp_path, capsys):
    for name in ["01", "02", "05"]:
        take(tmp_path, name)
    (tmp_path / "scenes.json").write_text(json.dumps(["01", "02", "03"]))

    assert takes(tmp_path) == ["01", "02"]
    assert untaken(tmp_path) == ["03"]
    assert capsys.readouterr().out.count("05: not in the scene list") == 1


def test_a_scene_needs_its_narration_and_some_room(tmp_path):
    (tmp_path / "narration").mkdir()
    sf.write(tmp_path / "narration" / "01.wav", np.zeros(24_000), 24_000)

    assert target_length(tmp_path, "01") == pytest.approx(1.0 + ROOM, abs=0.05)
    assert target_length(tmp_path, "02") is None


@pytest.mark.parametrize("source", ["record", "screen"])
def test_a_take_file_loads_and_saves_unchanged(tmp_path, source):
    data = {
        "frames": [["000000.jpg", 0.0], ["000001.jpg", 0.4]],
        "end": 1.2,
        "events": [{"t": 0.4, "kind": "click"}],
        "camera": [{"t": 0.1, "cx": 400.0, "cy": 300.0, "z": 1.5, "d": 0.8}],
        "caption": ["1", "A scene"],
        "size": [1600, 900],
        "scale": 2,
        "fast": [],
        "card": False,
        "source": source,
    }
    (tmp_path / "manifest.json").write_text(json.dumps(data))

    Take.load(tmp_path / "manifest.json").save(tmp_path / "again.json")

    assert (tmp_path / "again.json").read_text() == json.dumps(data)


def test_frames_old_keeps_the_newest_takes_of_each_scene(tmp_path):
    for count in range(work.OLD_TAKES + 2):
        take(tmp_path, "01")
        (tmp_path / "frames" / "01" / "count").write_text(str(count))
        work.retire(tmp_path, "01")
    take(tmp_path, "02")
    work.retire(tmp_path, "02")

    old = tmp_path / "frames-old"
    kept = sorted(int((p / "count").read_text()) for p in old.glob("01-*"))
    assert kept == [2, 3, 4]
    assert len(list(old.glob("02-*"))) == 1
