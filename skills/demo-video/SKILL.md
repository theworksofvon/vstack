---
name: demo-video
description: Make a narrated demo or product video of a web or desktop app. Use when the user asks for a demo video, product video, or narrated walkthrough of an app or feature.
compatibility: Claude Code, in a terminal or Claude Desktop's Code tab, records a web app itself; it needs uv and sets up the rest. Cowork, claude.ai and Claude Desktop film the user's screen with its own recorder while Claude in Chrome or computer use drives the app, then finish the video in the sandbox with pip packages.
---

Every command is `demo <command>`: `uv run <this skill's directory>/scripts/demo.py`,
or `python <this skill's directory>/scripts/demo.py` where there is no `uv`.
`demo --help` lists the commands.

Write every message for someone who does not code, and say what happens
in plain words. Run each command yourself instead of asking the user to.

In Claude Code on a Mac or Linux machine without `uv`, tell the user in 1
sentence that you will install a free tool that runs the video scripts,
then run `curl -LsSf https://astral.sh/uv/install.sh | sh` and use
`~/.local/bin/uv`. In a Cowork or claude.ai sandbox, run
`pip install numpy soundfile pillow imageio-ffmpeg` and use the `python`
form; Claude Code without `uv` also needs `playwright` in that line. The
first run downloads Chromium and the voice model by itself; say that it
takes a few minutes. The work folder is
`${XDG_CACHE_HOME:-$HOME/.cache}/vstack/demo-video/<slug>/`, never the repo.

## Path

A native app always takes the screen path. For a web app, run
`demo doctor <app url>` first. Its last line names the path:

- `path: record`: this machine drives a browser on the app. Follow the
  steps below.
- `path: record, once the app answers`: start the app (step 2), then
  follow the steps below.
- `path: screen`: the browser here cannot reach the user's app (a claude.ai
  or Cowork sandbox). Read [`SCREEN.md`](SCREEN.md) and follow it in place
  of the steps below; it uses the Mode section of this file and
  [`NARRATION.md`](NARRATION.md).
- `path: none`: tell the user the fix that `doctor` printed, and stop.

For each `no` line of `ffmpeg`, `chromium` or `app`, tell the user in 1
line what the video loses and the fix that `doctor` printed, then go on.

## Mode

Take the mode from the request; when it names none, use `demo`.

| mode      | for                                         | rules                                                                                                                            |
| --------- | ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `demo`    | showing a feature to people who will use it | no hook, no sales lines; narration says what the screen does; real speed, only dead time is cut                                  |
| `product` | selling it                                  | 1 problem card first, 1 closing card, narration names the benefit; action sped up to the narration's length, about 90 s in total |

A `launch` film (large moving text, the UI only as proof) is not built here.
When the user asks for one, offer `product` mode, and say the result will
not have large moving text.
The measured videos behind these rules are in [`REFERENCE.md`](REFERENCE.md);
read it when you set a length or a pace.

## Steps

1. **Brief.** Write the 1 thing the viewer must believe at the end, then
   3 to 6 scenes that prove it, each 1 action the viewer can follow. Pick a
   kebab-case slug. Run `demo init <slug>`.
2. **Get the app running and signed in.** Start it the way the project
   says. Services the app needs but the machine lacks get a local stand-in
   outside the repo; say so in the final report. If the app has a sign-in,
   run `demo login <slug> <url>` in the background. Tell the user that the
   sign-in is kept in the cache folder, in `profiles/<host>` and in the
   work folder's `state.json`, and that deleting those removes it. `login`
   first tries the saved sign-in of that app without a window. When it opens a window,
   tell the user: find the window titled **SIGN IN HERE (demo-video)**,
   not their own Chrome; sign in there; click **Accept** if an "Authorize
   App" screen shows. It prints each page the window reaches, so read its
   output to say where a sign-in stopped.
   Done when a plain page load of the app shows data.
3. **Narration first.** Read [`NARRATION.md`](NARRATION.md) now. Write
   `narration/NN.txt` per scene and card by its rules, and ask which voice
   the user wants. Unless the user reads it, run `demo narrate <slug>`;
   it prints each length. The picture is timed to these lengths.
4. **Rehearse by hand.** Before any scene code, walk the full flow once
   with a browser tool or a headed run, and write down for each scene the
   selector of each element and how long each wait is. Seed or reset data
   so a second take starts from the same state. A scene written from a
   guess fails mid-take and costs a full re-record.
   When you can start subagents and the demo has 3 scenes or more, read
   [`PARALLEL.md`](PARALLEL.md) now. It replaces steps 5 and 6.
5. **Write `scenes.py`** from the template `init` made, using
   [the scene API](#scene-api), each scene in [the scene shape](#scene-shape).
   One scene per narration file, same number. A scene can also live in its
   own `scene_NN.py` beside `scenes.py`; `record` loads both.
6. **Record.** `demo record <slug>`, or `demo record <slug> 03` for 1
   scene. After each scene, read `shots/NN.png` and 3 frames from
   `frames/NN/`; a scene is done when its last frame shows the state the
   narration names.
7. **Edit.** `demo edit <slug> --mode <mode>`. It prints each scene's
   length against its narration, and `frames/NN/cut.json` has the click
   and camera times. Make each line start when its beat starts: add a
   sentence before a line that starts too early, and cut words before one
   that starts late. Then run `narrate` and `edit` again. Done when each
   scene's length matches its narration.
8. **Build and check.** `demo build <slug>`, then `demo check <slug>`.
   Check must print `PASS`; on `FAIL`, it lists each fault. Then read the
   `final.sheet.jpg` it wrote; every scene must show what its narration
   says. In `demo` mode the `sound` line must show pauses at a third of
   the length or less; above that, add narration. Fix and rebuild until all
   3 hold. `build` sets the level to -18 LUFS. A `music.mp3`, `music.wav`
   or `music.m4a` in the work folder plays under the voice and goes down
   while it speaks; add one only when the user gives it.
9. **Report** the path of `final.mp4`, its length, the mode, the narrator
   used, what was a stand-in, and anything visible that the user did not
   ask for (a real name, an error row). When a model spoke the narration,
   say that it is an AI voice.

## Scene shape

A scene is 1 idea, told in 5 beats. Each beat has its narration, and the
talk runs on from one beat to the next.

| beat   | on screen                                                | tool                          |
| ------ | -------------------------------------------------------- | ----------------------------- |
| orient | the full page, still, for 1 s; the caption says the idea | caption of `@scene`, `d.wait` |
| point  | the camera goes to the thing the viewer must watch       | `d.ring(zoom=)` or `d.focus`  |
| act    | the click or the text, at a speed a person can follow    | `d.click`, `d.type`           |
| result | the thing that changed, marked                           | `d.ring` with a label         |
| hold   | the full page again, still                               | the tool adds this            |

Fixed, because the viewer needs it:

- The scene starts from a known state, set inside `d.cut()`.
- The last frame shows the result that the last narration line names.
- A ring label has 5 words at most and names what changed, not what to do.
- 1 main action. 2 or 3 are right only when they are 1 idea ("confirm
  one, or confirm a group").

Yours to choose: the zoom level, which element proves the result, how many
point and result beats a scene repeats, where a `d.notice` or a
fast-forward helps, and the caption words. When the app has a better way
to show the idea than these beats, use it and keep the 4 fixed rules.

## Scene API

`d` is the demo; `d.page` is the Playwright page for any locator or wait.

```python
from kit import card, scene, skip

card(
    "00",
    kicker="Product",
    title="The problem in <em>1 line</em>.",
    sub="...",
    seconds=5,
)


@scene("01", "Caption shown for the first 3 seconds")
def create(d):
    d.goto(APP)
    button = d.page.get_by_role("button", name="New asset")
    d.ring(button, zoom=1.3)  # ring, camera moves in
    d.click(button)  # cursor glides, ripple, click sound
    d.focus(d.page.get_by_role("dialog"), zoom=1.2)
    d.type("Greater Duchess")  # key sounds; types into the focused element
    with d.cut():  # this wait is not in the video
        d.page.get_by_text("Parsed").wait_for(timeout=600_000)
    with d.fast_forward("Remaining fields · 10× speed"):
        for row in rows:
            d.click(row)  # plays 10x, label on screen
    d.wide()  # camera back to the full page
```

Also: `d.wait(s)`, `d.until(video_seconds)`, `d.point(el)`, `d.notice(title,
detail)`, `d.shot(name)`, `skip("reason")` to drop a scene that cannot run.

Rules the tool cannot enforce:

- **The page stays as designed.** Zoom only with `d.focus` and `d.ring(zoom=)`:
  they write a camera note and the build crops the frames. Never scale,
  restyle or resize the app from a scene.
- **Zoom stops at 1.67x** at the default `--scale 2`; record with
  `--scale 3` for up to 2.5x.
- **After a click that opens a dialog, `d.focus` the dialog** in the next
  line, so the camera goes with it.
- **A long wait is a `d.cut()`; a long repeat is a `d.fast_forward()`.**
  Never leave either at real speed.

## Work folder

Each step reads and writes files in the work folder, so the user can
replace a step with their own tool that writes the same files.

| step                | reads                                                                               | writes                                                                                        |
| ------------------- | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `init`              | the slug                                                                            | `scenes.py`, `narration/`                                                                     |
| `login`             | the app's url                                                                       | `state.json`, `login.txt`                                                                     |
| script (you)        | the brief                                                                           | `narration/NN.txt`, `narration/pronounce.json`                                                |
| `narrate`           | `narration/NN.txt`, `narration/pronounce.json`                                      | `narration/NN.wav` (`NN.aiff` from `say`); a `.m4a`, `.mp3` or `.wav` of the user also counts |
| `record`            | `scenes.py`, `scene_NN.py`, `state.json`, `login.txt`                               | `frames/NN/` (frames and `manifest.json`), `scenes.json`, `shots/NN.png`                      |
| `mark` and `finish` | `marks.jsonl`, the screen recording, the narration lengths                          | `frames/NN/` (frames and `manifest.json`), `scenes.json`                                      |
| `edit`              | `frames/NN/manifest.json`, the narration lengths                                    | `frames/NN/cut.json`                                                                          |
| `build`             | `frames/NN/cut.json` (else `manifest.json`), the newest `narration/NN.*`, `music.*` | `final.mp4`; `preview.mp4` when you name only some scenes, or a scene has no take             |
| `check`             | `final.mp4`, `scenes.json`                                                          | `final.sheet.jpg`                                                                             |

`scenes.json` lists the scenes of the video; `build` and `check` leave out
a `frames/NN/` that it does not name. `frames/NN/manifest.json` is the
recording: `frames` (file and time), `end`, `events` (click and key
sounds), the `camera` list (`t`, `cx`, `cy` in page pixels, `z` zoom, `d`
seconds until the spring is 96% there), `caption`, `size`, `scale`,
`fast`, `card` and `source`. To move, retime or remove a zoom without a
new recording, edit a `camera` entry, then run `edit`, `build` and `check`
again. A new take moves the old one to `frames-old/`, which keeps the last
3 of each scene.

## When a command fails

`demo selftest` runs the full flow on a built-in page. Run it first, to
tell a tool fault from a scene fault.
