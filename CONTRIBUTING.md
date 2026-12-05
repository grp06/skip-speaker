# Contributing

Install Git, [uv](https://docs.astral.sh/uv/) and FFmpeg with `ffprobe`. The package supports Python 3.11 through 3.13.

```sh
git clone https://github.com/grp06/skip-speaker.git
cd skip-speaker
uv sync --locked --python 3.12
uv run skip-speaker --help
```

## Before opening a pull request

```sh
uv run ruff check
uv run ruff format --check
uv run python -m unittest discover -s tests -v
uv build
```

The tests generate their own audio and run without credentials or speech downloads. The picker tests bind an ephemeral loopback port. CI also installs the wheel outside the checkout to check that the player and weight manifest ship with it.

For changes to the browser picker, run `uv run skip-speaker recording.mp3 --pick --plan-only`. Try seeking, playing the exact selection, entering fractional times, submitting and cancelling. Test a WAV as well as an MP3 to cover preview conversion.

## Check a change to voice matching

1. Choose a recording you can use locally. Mark several intervals of clean target speech and several of other speakers. Include quick replies, long monologues and a speaker returning after a break. Track overlaps separately.
2. Use the same reference, threshold and input on both versions. Give each run a different output name. For example, run `uv run skip-speaker recording.mp3 --remove 1:12-1:22 --plan-only -o candidate.mp3 --json`.
3. Compare the keep ranges against your labels. Count seconds of the target that survived and seconds of other speakers that were lost. Exclude the selected reference from the score because it is always cut. Test another voice before drawing conclusions.
4. Listen around changed joins. A lower error count can still sound worse if a cut clips the next word. Report the recording length, reference length, rough runtime, both error counts and how you handled overlaps.

The analysis cache defaults to `$XDG_CACHE_HOME/skip-speaker` or `~/.cache/skip-speaker`. Set `SKIP_SPEAKER_CACHE` to override the entire path. Tests should use a temporary directory for cache writes.

For bug reports, include the command with private paths and tokens removed, the CLI and FFmpeg versions, and the source time where the edit went wrong. Share a recording only if you have permission.
