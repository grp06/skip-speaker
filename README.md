# Skip Speaker

Give it ten seconds of someone's voice and it cuts their speaking turns from the rest of the recording. It joins the remaining conversation with short fades and a small pause.

```sh
skip-speaker episode.mp3 --remove 1:12-1:22
```

That means “remove the person speaking from 1:12 to 1:22 wherever they speak.” You get `episode.edited.mp3` and an editable list of cuts. Your original stays intact.

Everything runs on your computer. No API key, account or transcript required.

## Install

On macOS with Homebrew, run

```sh
brew install uv ffmpeg git
uv tool install --python 3.12 git+https://github.com/grp06/skip-speaker
```

On Linux, install [uv](https://docs.astral.sh/uv/getting-started/installation/), Git and FFmpeg (including `ffprobe`), then run the same `uv tool install` command. If your shell can't find `skip-speaker`, run `uv tool update-shell` and reopen your terminal.

The first edit downloads about 37 MB of voice analysis files. After that, local files work offline.

## Pick a voice by ear

```sh
skip-speaker episode.mp3
```

A player opens in your browser. You can also request it explicitly with `--pick`. Find a stretch where just that person is talking, click **Select 10 s from here**, then **Play sample**. Adjust either end if you hear someone else. Click **Use this voice** and follow progress in the terminal.

<img src="docs/picker.png" width="490" alt="Local audio player with a ten-second voice sample selected from 1:12 to 1:22, playback controls and editable start and end times">

The player runs on localhost and closes its connection after you choose. Use **Cancel** or press Ctrl+C in the terminal to stop. If the browser doesn't open, copy the local link printed in the terminal.

## Already know the timestamp?

| What you want | Command |
| --- | --- |
| Use ten seconds starting at 1:12 | `skip-speaker episode.mp3 --remove 1:12` |
| Set exact boundaries | `skip-speaker episode.mp3 --remove 72.5-83.2` |
| Try ten minutes of finished audio | `skip-speaker episode.mp3 --remove 1:12 --limit 10:00 -o sample.mp3` |
| Edit the audio from a video | `skip-speaker interview.mp4 --remove 0:45 -o interview.m4a` |
| Set the pause between cuts | `skip-speaker episode.mp3 --remove 1:12 --gap 0.35 -o spaced.wav` |

Use seconds, `M:SS` or `H:MM:SS`. Choose 2 to 120 seconds of solo speech. Ten clean seconds usually make a better reference than a long clip with several voices. The selected range itself is cut when it comes from the recording you're editing.

You can also pass a direct HTTPS audio link or a YouTube watch URL in quotes. A watch link with a playlist downloads just the selected episode. Some YouTube downloads need Deno. If a download fails, try the publisher's podcast file. URL inputs default to `edited.mp3` in the current directory.

## Skip the same host every week

Save the voice once. Then you can find the same person even if someone else opens the next episode.

```sh
skip-speaker first.mp3 --remove 0:20-0:30 --save-reference host.wav
skip-speaker next.mp3 --reference host.wav
```

The WAV contains the actual voice clip. Keep it private if the recording is private. For a folder of episodes, put the outputs in a separate directory.

```sh
for file in episodes/*.mp3; do
  skip-speaker "$file" --reference host.wav -o "edited/$(basename "$file")"
done
```

## Fix a cut

Each analysis writes a small JSON file alongside the output. For the first example it's `episode.edits.json`. The numbers say which parts of the **original** to keep, in seconds.

```json
{
  "gap_seconds": 0.18,
  "keep_seconds": [[0, 72], [85.4, 180]]
}
```

If the next reply starts a little earlier, change `85.4` to `85.1`. Render again against the same recording without repeating voice analysis.

```sh
skip-speaker episode.mp3 --edits episode.edits.json -o revised.mp3
```

Add `--plan-only` to an analysis command to inspect the ranges before exporting audio. Use a new output name for each edit. Existing files are never overwritten.

## How well does it work?

Skip Speaker groups speech by voice and compares each group to your sample. A second pass checks short replies against the other voices in the conversation. This helps catch interruptions and put back lines that belong to someone else.

- **If the voice keeps slipping through**, try a cleaner clip or lower `--threshold` from 0.56 to 0.50.
- **If other speakers disappear**, raise it to 0.64. The threshold is a similarity score.
- **If people talk over each other**, a cut can remove both voices. Laughter and brief reactions can slip through. Listen around the joins if the exact wording matters.
- **If the sample ends mid-sentence**, adjust the last keep range. The time limit counts the finished audio, including pauses.

## Scripts and agents

```sh
skip-speaker episode.mp3 --remove 1:12 --plan-only --json
```

With `--json`, editing commands never open a browser. They write one result to stdout and progress to stderr. Check `ok` and `warnings`. The result includes absolute paths, durations and the number of kept ranges. See the [agent guide](AGENTS.md) for exit codes and the result format. To use the optional [agent skill](skills/skip-speaker/SKILL.md), copy the whole `skills/skip-speaker` folder from a checkout into your agent’s skills directory.

## Development and license

See [Contributing](CONTRIBUTING.md) for setup, tests and how to check accuracy. Run `skip-speaker --help` for all options.

The code is [MIT licensed](LICENSE). The [segmentation](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models) and [voice matching](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) files download separately and have their own terms. Their URLs and checksums are in the [download manifest](src/skip_speaker/weights.json).
