# Working with Skip Speaker

## Run an edit

From this checkout use `uv run skip-speaker`. An installed copy works from any directory. Use absolute paths when the working directory may change. The first analysis needs network access to fetch the verified weights. Local input and cached weights work offline.

Use `--json` for unattended edits. Specify a solo time range, a separate voice sample, or a saved edit list. If the user only gives a name and there is no reliable reference, ask for a timestamp. In an interactive session they can select it with `--pick`.

```sh
uv run skip-speaker interview.mp3 --remove 1:12-1:22 --json -o short.mp3
uv run skip-speaker interview.mp3 --edits short.edits.json --json -o revised.mp3
```

- `--remove` identifies the speaker for the whole source. A single timestamp selects the next ten seconds. With `--reference`, timestamps refer to that file.
- `--limit` caps finished audio including gaps. Omit it for full episodes. One watch URL selects one video.
- `--plan-only` writes the edit list. Its `keep_seconds` pairs are ordered, non-overlapping source times. Replay against the identical source. Dynamic ads can shift times.
- `--save-reference` writes actual speech to a WAV. Keep private audio, edit lists, URL credentials and downloaded weights out of commits and issue reports.

## Result contract

Read stdout as one JSON object for an editing command. Progress and diagnostics go to stderr. Help and version print plain text.

| Exit | Meaning |
| --- | --- |
| 0 | Success. Read `warnings` before describing the result. |
| 1 | Input, analysis, download or export failed. Inspect the error and any existing edit list before retrying. |
| 2 | Invalid CLI usage. Check `--help`. |
| 130 | Interrupted from the terminal. |

Success includes `ok`, `output` (null for a plan), `edits`, `reference_seconds` (null on replay), `saved_reference` (nullable), `source_seconds`, `output_seconds`, `ranges` and `warnings`. Output duration is estimated for a plan. Failure returns `ok: false` and `error`. A completed analysis can leave a valid edit list if the later export fails. Use `--edits` to resume.

Report what you verified. A successful encode alone cannot establish that every interruption is gone. When the goal is a cleaned-up conversation, check the transitions for lost words, overlapping speech and dangling answers.

## Change the code

- `src/skip_speaker/cli.py` owns flags, output paths and JSON. `times.py` owns time parsing and the portable edit format.
- `media.py` fetches one source and checksum-verified weights. `picker.py` and `picker.html` provide the one-use loopback player.
- `detect.py` matches voices independently in overlapping sections. Speaker IDs can change between sections. `render.py` streams the original through the selected cuts.
- Keep replay independent of voice analysis. Preserve non-interactive JSON, local processing, original-time coordinates and refusal to overwrite files.
- Run the commands in [CONTRIBUTING.md](CONTRIBUTING.md). Add a regression test for changed behavior. Keep default tests offline with generated fixtures. Check both missed target speech and wrongly removed other speech when tuning detection.
