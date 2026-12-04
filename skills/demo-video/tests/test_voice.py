import sys

import pytest
import soundfile as sf
import voice

# A narrator plugin: 10 ms of sound per letter, at a rate unlike the skill's.
NARRATOR = """#!{python}
import sys, wave
text = open(sys.argv[1]).read()
with open("{log}", "a") as log:
    log.write(text + "|")
with wave.open(sys.argv[2], "wb") as out:
    out.setnchannels(1)
    out.setsampwidth(2)
    out.setframerate(16000)
    out.writeframes(b"\\x00\\x10" * 160 * len(text))
"""


@pytest.fixture
def out(tmp_path):
    (tmp_path / "narration").mkdir()
    return tmp_path


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    folder = tmp_path / "narrators"
    folder.mkdir()
    log = tmp_path / "heard.txt"
    script = folder / "beeper"
    script.write_text(NARRATOR.format(python=sys.executable, log=log))
    script.chmod(0o755)
    monkeypatch.setattr(voice, "NARRATORS", folder)
    return log


def test_a_narrator_plugin_speaks_plain_text_and_the_skill_adds_the_pauses(out, plugin):
    (out / "narration" / "01.txt").write_text("Open MI. [pause 1.0] Done.")
    (out / "narration" / "pronounce.json").write_text('{"MI": "M I"}')

    voice.narrate(out, 1.0, "beeper")

    assert plugin.read_text() == "Open M I.|Done.|"
    audio, rate = sf.read(out / "narration" / "01.wav")
    letters = len("Open M I.") + len("Done.")
    assert len(audio) / rate == pytest.approx(letters * 0.01 + 1.0, abs=0.02)


def test_an_unknown_voice_lists_the_narrators_there_are(out, plugin):
    (out / "narration" / "01.txt").write_text("Hello.")

    with pytest.raises(SystemExit, match="no narrator named nobody.*beeper.*af_heart"):
        voice.narrate(out, 1.0, "nobody")


def test_the_voice_clone_without_uv_says_so(out, monkeypatch):
    (out / "narration" / "01.txt").write_text("Hello.")
    monkeypatch.setattr(voice.shutil, "which", lambda name: None)

    with pytest.raises(SystemExit, match="install uv"):
        voice.narrate(out, 1.0, "me")
