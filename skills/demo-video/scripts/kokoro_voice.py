#!/usr/bin/env -S uv run --script
# /// script
# requires-python = "==3.12.*"
# dependencies = ["kokoro>=0.9", "soundfile", "numpy"]
# ///
"""Read narration text to audio with Kokoro, a local voice model.

  kokoro_voice.py <folder> --voice V --speed N     each NN.txt -> NN.wav
  kokoro_voice.py --samples <folder> --text "..."  1 file per voice, to compare them

The narration text rules are in narration_text.py.
"""

import argparse
from functools import cache
from pathlib import Path

import soundfile as sf
from narration_text import Voice, narrate, render

RATE = 24_000
SAMPLE_TEXT = (
    "This is how I sound when I show you the product. Each step takes a few seconds."
)

# name: (who, character). The first letter is the accent, the second the sex.
VOICES = {
    "af_heart": ("American woman", "warm, the default"),
    "af_bella": ("American woman", "bright, more energy"),
    "af_nicole": ("American woman", "soft, close to a whisper"),
    "af_sarah": ("American woman", "even, neutral"),
    "am_michael": ("American man", "even, neutral"),
    "am_fenrir": ("American man", "deep, firm"),
    "am_puck": ("American man", "light, quick"),
    "am_adam": ("American man", "low, plain"),
    "bf_emma": ("British woman", "clear, formal"),
    "bf_isabella": ("British woman", "soft"),
    "bm_george": ("British man", "mature, formal"),
    "bm_fable": ("British man", "storyteller"),
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("--voice", default="af_heart")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--samples", action="store_true")
    parser.add_argument("--text", default=SAMPLE_TEXT)
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    if args.samples:
        for voice, (who, character) in VOICES.items():
            path = args.folder / f"{voice}.wav"
            audio = render(args.text, {}, RATE, _kokoro(voice, args.speed))
            sf.write(path, audio, RATE)
            print(f"{path}  {who}, {character}")
        return
    narrate(args.folder, RATE, _kokoro(args.voice, args.speed))


@cache
def _pipe(code: str):
    """The Kokoro pipeline of 1 accent: a for American English, b for British."""
    # Imported here: voice.py reads VOICES in an environment without Kokoro.
    from kokoro import KPipeline

    return KPipeline(lang_code=code)


def _kokoro(voice: str, speed: float) -> Voice:
    def say(line: str):
        spoken = _pipe(voice[0])(line, voice=voice, speed=speed)
        return (audio for _, _, audio in spoken)

    return say


if __name__ == "__main__":
    main()
