# Narration

Read this at the narration step. It covers how to write `narration/NN.txt`,
how to pick the voice, and how to plug in another voice.

## Writing it

Write it as a colleague talks through a screen share: the voice keeps
going, and each sentence leads to the next.

- **Talk through the scene.** The narration is as long as its picture,
  within 1 s. Silence is a breath between 2 sentences.
- **Fill a wait with talk**, in this order: a detail the screen shows (a
  number, a name, a place on the page); the reason for the step; a short
  aside or a question to the viewer; a link to the next step.
- **Say only what this take shows.** Read the frames before a detail goes
  in: a count, a field name and a word such as "missing" must match the
  recording.
- **Use spoken words:** contractions, "we" and "you", "Now", "And there it
  is". 1 idea per sentence, 12 words at most.
- **Check that each sentence fits in 1 breath.**
- **An empty line is a 0.5 s breath.** `[pause 1.0]` is for a beat that no
  true sentence can fill; 1 s is the most.
- **Too long? Cut words.** Keep `--speed` at 1.0; a faster voice sounds
  pressed.
- **Words the voice can say wrong:** before the first `narrate`, list each
  product name, short form and place name in `narration/pronounce.json`,
  as `{"MI": "M I", "PFS": "P F S"}`. After it, ask the user to play 1 file
  and name any word that sounds wrong, then run `narrate` again.

The same beat, flat and then spoken:

```text
Select a field.
[pause 1.0]
The report opens at the page, with the quote marked.
```

```text
Pick any field, say, the stoping method.

The report jumps to the right page, and the quote is marked for you.
```

## Voice

`demo narrate <slug> --voice <name>` reads each `narration/NN.txt` to
`NN.wav`. Ask the user which voice they want before the first `narrate`:

| voice                              | how                                                                                                                                                                                | where it runs                                                               |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| a stock voice (default `af_heart`) | `--voice <name>`; `demo voices` writes 1 sample per voice, American and British, women and men, to offer                                                                           | everywhere: Kokoro, a local model, free                                     |
| the user's own, cloned             | 1 time: `demo clone record` films 15 s from the microphone while the user reads the passage it prints, or `demo clone <file>` takes a recording of that passage. Then `--voice me` | Claude Code on a Mac with Apple silicon: Qwen3-TTS, local, free, no account |
| a narrator plugin                  | the user's own text-to-speech, installed as in [Narrator plugins](#narrator-plugins); `--voice <its file name>`                                                                    | wherever its file runs                                                      |
| the user reads it                  | the user records each scene's text; save each take as `narration/NN.m4a` (or `.wav`, `.mp3`), and skip `narrate`                                                                   | everywhere                                                                  |

`--voice` looks for a narrator plugin of that name first, then `me`, then a
Kokoro voice; any other name stops with a list of the voices there are.
So a plugin named `me` or after a Kokoro voice replaces that voice.
When Kokoro cannot run, `narrate` falls back to the macOS `say` voice,
which has no pauses.

A cloned voice is the user's own only: clone no one else's. Tone comes
from the voice and the text; no model here has a control for emotion.

## Narrator plugins

A narrator plugin is any executable file in
`~/.config/demo-video/narrators/`. Its file name is its voice name.
`narrate` calls it as `<file> <in.txt> <out.wav>`, once for each piece of
text between 2 pauses, and the file must write audio there (WAV, or any
format ffmpeg reads). The plugin gets plain UTF-8 text with `pronounce.json`
already applied; `narrate` adds the pauses and writes `narration/NN.wav`.
`--speed` does not reach a plugin. `demo voices` writes a sample for each
plugin too, and `demo doctor` lists them.

A plugin that calls a hosted service sends the narration text to that
service: tell the user so before the first `narrate` with it.

An example for OpenAI's speech API, which the user owns and edits. Save it
as `~/.config/demo-video/narrators/openai`, run `chmod +x` on it, and
export `OPENAI_API_KEY` in the shell that runs `demo`. It needs `jq`, which
older macOS versions do not include:

```sh
#!/bin/sh
# Example narrator plugin: $1 is the text file, $2 the WAV to write.
jq -n --rawfile text "$1" \
  '{model: "gpt-4o-mini-tts", voice: "alloy", input: $text, response_format: "wav"}' |
  curl -sSf https://api.openai.com/v1/audio/speech -o "$2" --data-binary @- \
    -H "Authorization: Bearer $OPENAI_API_KEY" -H "Content-Type: application/json"
```
