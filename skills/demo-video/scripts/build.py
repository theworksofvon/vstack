"""The build: joins the recorded scenes and their narration into final.mp4.

Per scene: the frames become a 30 fps clip, the camera notes become a crop
that moves, the caption is drawn on top, and the click and key sounds are
mixed under the narration.
"""

import sys
from pathlib import Path

import camera
import numpy as np
import soundfile as sf
from media import LOUDNESS, concat, run, seconds, sound
from PIL import Image, ImageDraw, ImageFont
from work import Take, manifest, narration, takes, untaken

FPS = 30
RATE = 48_000
LEAD = 0.3  # silence before the narration of a scene
TAIL = 0.5  # the least picture after the narration ends
FADE = 0.5  # seconds of the fade into and out of a title card
PAD = 0.5  # seconds of held last frame past the segment's end, cut off by -t
SHORTEST = 0.001  # seconds: ffmpeg shows a frame with no duration not at all
MUSIC = 0.16  # the music level under the voice, as a part of full level: a first guess
MUSIC_FILES = {".mp3", ".wav", ".m4a"}
FONTS = [
    ("/System/Library/Fonts/Helvetica.ttc", 1),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
]
# The caption: a pill with a step badge, in output pixels, shown from second
# CAPTION_IN to CAPTION_OUT, CAPTION_BOTTOM above the bottom edge.
CAPTION_IN, CAPTION_OUT, CAPTION_FADE, CAPTION_BOTTOM = 0.4, 3.4, 0.4, 18
TEXT_SIZE, STEP_SIZE = 30, 22
PILL_HEIGHT, PILL_RADIUS, PILL_PAD, PILL_END, GAP = 72, 36, 16, 36, 22
BADGE_PAD, BADGE_INSET, BADGE_RADIUS = 18, 14, 22
MARGIN = 20  # room round the pill for its shadow
CLEAR, SHADOW, NAVY = (0, 0, 0, 0), (0, 0, 0, 70), (11, 18, 32, 242)
AMBER, INK, WHITE = (245, 179, 1, 255), (26, 19, 0, 255), (255, 255, 255, 255)
# A click is a press, then a release: (delay s, pitch Hz, length s, level).
CLICK = [(0.0, 2300, 0.03, 0.42), (0.075, 3100, 0.022, 0.26)]
KEY_PITCH, KEY_LENGTH, KEY_LEVEL = (1500, 2100), 0.02, (0.09, 0.14)


def build(out: Path, names: list[str] | None) -> Path:
    (out / "segments").mkdir(exist_ok=True)
    every = takes(out)
    missing = untaken(out)
    if missing:
        print(f"no take of {missing}: this build is a preview", flush=True)
    scenes = names or every
    unknown = [name for name in scenes if name not in every]
    if unknown:
        sys.exit(f"no take of {unknown}; the takes are {every}")
    cards = {name for name in scenes if manifest(out / "frames" / name).card}
    parts = [
        segment(
            out,
            scene,
            after_card=index > 0 and scenes[index - 1] in cards,
            before_card=index + 1 < len(scenes) and scenes[index + 1] in cards,
        )
        for index, scene in enumerate(scenes)
    ]
    listing = out / "segments" / "list.txt"
    listing.write_text("".join(concat(part) for part in parts))
    whole = scenes == every and not missing
    final = out / ("final.mp4" if whole else "preview.mp4")
    if not whole:
        # `check` reads final.mp4: an older one must not pass for this build.
        (out / "final.mp4").unlink(missing_ok=True)
    joined = out / "segments" / "joined.mp4"
    listed = ["-f", "concat", "-safe", "0", "-i", str(listing)]
    run("-y", *listed, "-c", "copy", str(joined))
    _master(out, joined, final)
    print(final, f"{seconds(final):.1f} s", flush=True)
    return final


def segment(out: Path, scene: str, after_card: bool, before_card: bool) -> Path:
    frames, parts = out / "frames" / scene, out / "segments"
    take = manifest(frames)
    picture = take.end - take.frames[0].t
    voice = narration(out, scene)
    spoken = seconds(voice) if voice else 0.0
    total = max(picture, LEAD + spoken + TAIL) if voice else picture
    voice = voice or _silence(parts / f"{scene}.silent.wav")
    seed = len(scene) + sum(map(ord, scene))
    sfx = _sound_track(parts / f"{scene}.sfx.wav", seed, take.events, total)
    inputs = ["-f", "concat", "-safe", "0", "-i", str(_listing(frames, take))]
    inputs += ["-i", str(voice), "-i", str(sfx)]
    caption = bool(take.caption) and not take.card
    if caption:
        image = _caption_image(parts / f"{scene}.caption.png", *take.caption)
        inputs += ["-loop", "1", "-i", str(image)]
    graph = _filters(
        take,
        picture,
        total,
        fade_in=take.card or after_card,
        fade_out=take.card or before_card,
        caption=caption,
    )
    path = parts / f"{scene}.mp4"
    run(
        *["-y", *inputs, "-filter_complex", graph],
        *["-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}"],
        *["-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p"],
        *["-r", str(FPS), "-c:a", "aac", "-b:a", "160k"],
        *["-ar", str(RATE), "-ac", "2", str(path)],
    )
    print(
        f"{scene}: picture {picture:.1f} s, narration {spoken:.1f} s, segment {total:.1f} s, "
        f"{len(take.events)} sounds, {len(take.camera)} camera moves",
        flush=True,
    )
    return path


def _master(out: Path, joined: Path, final: Path) -> None:
    """Puts the music file of the folder, when it has one, under the voice; then sets the loudness."""
    music = next(
        (p for p in sorted(out.glob("music.*")) if p.suffix in MUSIC_FILES), None
    )
    encode = ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
    encode += ["-ar", str(RATE), "-ac", "2"]
    if music:
        length = seconds(joined)
        # The voice pushes the music down while it speaks; the music fades out at the end.
        mix = (
            f"[1:a]aresample={RATE},volume={MUSIC},afade=t=in:d=1.5,"
            f"afade=t=out:st={length - 2:.2f}:d=2[bed];"
            "[0:a]asplit[voice][key];"
            "[bed][key]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=500[low];"
            "[voice][low]amix=inputs=2:normalize=0:duration=first[a]"
        )
        mixed = joined.with_name("mixed.mp4")
        run(
            *["-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(music)],
            *["-filter_complex", mix, "-map", "0:v", "-map", "[a]", *encode],
            *["-t", f"{length:.3f}", str(mixed)],
        )
        joined = mixed
    # Measure, then 1 fixed gain: a short clip with long pauses misleads a 1-pass leveller.
    measured = sound(joined)[0]
    gain = 0.0 if measured is None else LOUDNESS - measured
    level = ["-af", f"volume={gain:.2f}dB,alimiter=limit=0.89"]
    run("-y", "-i", str(joined), *level, *encode, "-movflags", "+faststart", str(final))


def _listing(frames: Path, take: Take) -> Path:
    """The ffmpeg concat list that shows each frame until the next one."""
    ends = [frame.t for frame in take.frames[1:]] + [take.end]
    lines = [
        concat(frames / frame.name) + f"duration {max(until - frame.t, SHORTEST):.4f}\n"
        for frame, until in zip(take.frames, ends, strict=True)
    ]
    # The concat demuxer drops the last duration unless the last file repeats.
    lines.append(concat(frames / take.frames[-1].name))
    listing = frames / "list.txt"
    listing.write_text("".join(lines))
    return listing


def _filters(
    take: Take,
    picture: float,
    total: float,
    *,
    fade_in: bool,
    fade_out: bool,
    caption: bool,
) -> str:
    """The picture: camera, held last frame, fades and caption; the sound: voice over clicks."""
    crop = camera.crop(take.camera, take.size, take.scale, FPS)
    held = max(total - picture, 0) + PAD
    video = f"[0:v]fps={FPS},{crop},tpad=stop_mode=clone:stop_duration={held:.3f}"
    # Scene to scene is a straight cut: a dip to black between 2 bright pages is a flash.
    if fade_in:
        video += f",fade=t=in:st=0:d={FADE}"
    if fade_out:
        video += f",fade=t=out:st={total - FADE:.3f}:d={FADE}"
    if caption:
        video += (
            "[base];"
            f"[3:v]format=rgba,fade=t=in:st={CAPTION_IN}:d={CAPTION_FADE}:alpha=1,"
            f"fade=t=out:st={CAPTION_OUT}:d={CAPTION_FADE}:alpha=1[cap];"
            f"[base][cap]overlay=x=(W-w)/2:y=H-h-{CAPTION_BOTTOM}:shortest=0[v]"
        )
    else:
        video += "[v]"
    audio = (
        f"[1:a]aresample={RATE},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={total:.3f}[voice];"
        "[voice][2:a]amix=inputs=2:normalize=0:duration=first[a]"
    )
    return f"{video};{audio}"


def _caption_image(path: Path, step: str, text: str) -> Path:
    big, small = _font(TEXT_SIZE), _font(STEP_SIZE)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    badge_w = int(probe.textlength(step, font=small) + 2 * BADGE_PAD)
    text_w = probe.textlength(text, font=big)
    width = int(PILL_PAD + badge_w + GAP + text_w + PILL_END)
    m, height = MARGIN, PILL_HEIGHT
    middle, badge_x = m + height / 2, m + PILL_PAD
    image = Image.new("RGBA", (width + 2 * m, height + 2 * m), CLEAR)
    draw = ImageDraw.Draw(image)
    shadow = (m + 2, m + 6, width + m - 2, height + m + 2)
    draw.rounded_rectangle(shadow, PILL_RADIUS, fill=SHADOW)
    draw.rounded_rectangle((m, m, width + m, height + m), PILL_RADIUS, fill=NAVY)
    badge = (badge_x, m + BADGE_INSET, badge_x + badge_w, m + height - BADGE_INSET)
    draw.rounded_rectangle(badge, BADGE_RADIUS, fill=AMBER)
    draw.text((badge_x + BADGE_PAD, middle), step, font=small, fill=INK, anchor="lm")
    at = (badge_x + badge_w + GAP, middle)
    draw.text(at, text, font=big, fill=WHITE, anchor="lm")
    image.save(path)
    return path


def _font(size: int):
    for path, index in FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size, index=index)
    return ImageFont.load_default(size)


def _tick(rng, pitch: float, length: float, level: float) -> np.ndarray:
    t = np.arange(int(RATE * length)) / RATE
    tone = np.sin(2 * np.pi * pitch * t) * np.exp(-t / (length / 5))
    noise = rng.standard_normal(len(t)) * np.exp(-t / 0.0012)
    return level * (0.75 * tone + 0.5 * noise)


def _sound_track(path: Path, seed: int, events: list[dict], total: float) -> Path:
    rng = np.random.default_rng(seed)
    track = np.zeros(int(RATE * (total + 1)))

    def place(at: float, sample: np.ndarray) -> None:
        start = int(RATE * at)
        if start < 0 or start >= len(track):
            return
        end = min(len(track), start + len(sample))
        track[start:end] += sample[: end - start]

    for event in events:
        at = event["t"]
        if event["kind"] == "click":
            for delay, pitch, length, level in CLICK:
                place(at + delay, _tick(rng, pitch, length, level))
        elif event["kind"] == "key":
            pitch = rng.uniform(*KEY_PITCH)
            place(at, _tick(rng, pitch, KEY_LENGTH, rng.uniform(*KEY_LEVEL)))
    sf.write(path, np.clip(track[: int(RATE * total)], -1, 1), RATE)
    return path


def _silence(path: Path) -> Path:
    """A tenth of a second of silence, for a scene with no narration."""
    sf.write(path, np.zeros(RATE // 10), RATE)
    return path
