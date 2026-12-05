---
name: skip-speaker
description: Remove a recurring speaker from a podcast, interview or recording using a short time range or a separate voice sample. Use for shortening audio by cutting one person's turns, including across episodes. Overlapping voices can be lost together.
---

# Skip Speaker

Use the installed `skip-speaker` command. In a checkout, use `uv run skip-speaker`. If neither is available, use `uvx --python 3.12 --from git+https://github.com/grp06/skip-speaker skip-speaker`. FFmpeg and ffprobe must be on PATH.

Choose a clean solo stretch from the user's timestamps or an available reference recording. If the target is unclear, ask for a timestamp or let the user choose with `--pick` in an interactive terminal. A name alone cannot identify the voice.

For unattended work, pass `--json`. Quote paths and URLs. Use a fresh output name. Progress goes to stderr. Read one JSON object from stdout and check the exit status.

```sh
skip-speaker episode.mp3 --remove 1:12-1:22 -o edited.mp3 --json
skip-speaker another.mp3 --reference host.wav --limit 10:00 -o sample.mp3 --json
```

The range selects a voice for the entire recording. A single start time selects ten seconds. The limit counts finished audio. Leave it off for a whole episode. One watch URL processes one video. For repeated episodes, use `--save-reference host.wav` on the first edit if a reusable voice clip is wanted.

For review before export, add `--plan-only`. Inspect the returned `edits` file. Its `keep_seconds` pairs refer to the original timeline. Replay corrected ranges against the same source with `skip-speaker episode.mp3 --edits edited.edits.json -o final.mp3 --json`.

Report the output path and duration. Distinguish an automatic edit from one you checked. If too much speech survives, try a cleaner sample or lower `--threshold` slightly from 0.56. Raise it if other speakers disappear. Brief reactions may survive and simultaneous speech can be cut together.
