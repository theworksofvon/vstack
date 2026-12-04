"""The narrator that `--voice` names: a narrator plugin, the user's cloned voice
(clone.py), or a Kokoro voice (kokoro_voice.py); the macOS `say` voice when
Kokoro cannot run. Each voice model runs in its own environment, through uv.

A narrator plugin is any executable file in NARRATORS, called as
`<file> <in.txt> <out.wav>` once per piece of text. It gets plain text, with
the pronunciations applied; narration_text.py adds the pauses.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import narration_text
import soundfile as sf
from kokoro_voice import SAMPLE_TEXT, VOICES
from media import run
from work import CONFIG, ROOT

HERE = Path(__file__).parent
NARRATORS = CONFIG / "narrators"
PLUGIN_RATE = 24_000  # each plugin's audio is converted to this rate, mono
SAY_RATE = 175  # words per minute of `say` at speed 1
SAMPLE_SECONDS = 15


def narrate(out: Path, speed: float, voice: str) -> None:
    folder = out / "narration"
    if not list(folder.glob("*.txt")):
        sys.exit(f"no narration/NN.txt in {out}")
    if voice in narrators():
        narration_text.narrate(folder, PLUGIN_RATE, _plugin(NARRATORS / voice))
        print(f"narrator: the {voice} plugin")
        return
    if voice == "me":
        if _run("clone.py", "speak", str(folder)):
            sys.exit("the voice clone did not run: see the error above")
        print("narrator: your voice, Qwen3-TTS clone")
        return
    if voice not in VOICES:
        if (NARRATORS / voice).is_file():
            sys.exit(f"{NARRATORS / voice} is not executable: run chmod +x on it")
        sys.exit(
            f"no narrator named {voice}. The narrator plugins in {NARRATORS}: "
            f"{', '.join(narrators()) or 'none'}. `me`: your cloned voice. "
            f"The Kokoro voices: {', '.join(VOICES)}."
        )
    if not _run(
        "kokoro_voice.py", str(folder), "--voice", voice, "--speed", str(speed)
    ):
        print(f"narrator: Kokoro, {voice}, speed {speed}")
        return
    _say(folder, speed)


def narrators() -> list[str]:
    if not NARRATORS.is_dir():
        return []
    found = [p for p in NARRATORS.iterdir() if p.is_file() and os.access(p, os.X_OK)]
    return sorted(p.name for p in found)


def samples(text: str | None) -> None:
    """1 sample file per narrator plugin and per Kokoro voice, to listen and pick."""
    folder = ROOT / "voices"
    folder.mkdir(parents=True, exist_ok=True)
    for name in narrators():
        path = folder / f"{name}.wav"
        audio = narration_text.render(
            text or SAMPLE_TEXT, {}, PLUGIN_RATE, _plugin(NARRATORS / name)
        )
        sf.write(path, audio, PLUGIN_RATE)
        print(f"{path}  narrator plugin")
    extra = ["--text", text] if text else []
    if _run("kokoro_voice.py", str(folder), "--samples", *extra):
        sys.exit("Kokoro did not run")


def save_voice(recording: str | None, text: str | None) -> None:
    """Saves the user's voice sample: a file, or SAMPLE_SECONDS from the microphone now."""
    from clone import PASSAGE

    if not recording:
        sys.exit(
            f"give a recording, or `record` to use the microphone. Read this:\n{PASSAGE}"
        )
    if recording == "record":
        recording = str(ROOT / "voice-take.wav")
        print(
            f"recording {SAMPLE_SECONDS} s. Read this aloud now:\n\n  {PASSAGE}\n",
            flush=True,
        )
        microphone = ["-f", "avfoundation", "-i", ":0", "-t", str(SAMPLE_SECONDS)]
        run("-v", "error", "-y", *microphone, recording)
        text = PASSAGE
    extra = ["--text", text] if text else []
    sys.exit(_run("clone.py", "keep", recording, *extra))


def _plugin(path: Path) -> narration_text.Voice:
    def say(line: str):
        with tempfile.TemporaryDirectory() as tmp:
            text = Path(tmp) / "in.txt"
            spoken = Path(tmp) / "out.wav"
            mono = Path(tmp) / "mono.wav"
            text.write_text(line, encoding="utf-8")
            try:
                done = subprocess.run([str(path), str(text), str(spoken)], check=False)
            except OSError as error:
                sys.exit(f"the {path.name} narrator did not start: {error}")
            if done.returncode or not spoken.exists() or not spoken.stat().st_size:
                sys.exit(f"the {path.name} narrator wrote no audio for: {line[:80]}")
            convert = ["-ac", "1", "-ar", str(PLUGIN_RATE), str(mono)]
            run("-v", "error", "-y", "-i", str(spoken), *convert)
            return [sf.read(mono, dtype="float32")[0]]

    return say


def _say(folder: Path, speed: float) -> None:
    if not shutil.which("say"):
        sys.exit("no narrator: fix Kokoro, or put narration/NN.wav there by hand")
    for text in sorted(folder.glob("*.txt")):
        subprocess.run(
            ["say", "-r", str(int(SAY_RATE * speed)), "-o"]
            + [str(text.with_suffix(".aiff")), "-f", str(text)],
            check=True,
        )
    print("narrator: macOS say (Kokoro did not run; pauses and voices need Kokoro)")


def _run(script: str, *args: str) -> int:
    """Runs a voice model script in its own environment, with uv; its exit code.

    Without uv, Kokoro installs with pip into this Python; the clone cannot run.
    """
    uv = shutil.which("uv")
    if uv:
        command = [uv, "run", "--quiet", str(HERE / script)]
    elif script == "kokoro_voice.py":
        # A failed install shows in the run below, which then fails too.
        pip = [sys.executable, "-m", "pip", "install", "-q", "kokoro>=0.9", "soundfile"]
        subprocess.run(pip, check=False)
        command = [sys.executable, str(HERE / script)]
    else:
        sys.exit(
            f"{script} runs with uv, and this machine has none: install uv from https://docs.astral.sh/uv/"
        )
    return subprocess.run([*command, *args], check=False).returncode
