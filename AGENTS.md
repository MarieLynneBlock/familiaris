# Familiaris

Read [README.md](README.md) first. It describes the loop and the commands.

- This repository is public. The user's diary and figures live in `~/.familiaris`.
  Never copy them, or anything derived from them, into this repository.
- Do not open `~/.familiaris` unless the user asks.
- `collect` stores counts and times only. Never store or print prompt text,
  file paths, or project names from the logs.
- Tests use made-up logs, never real ones.
- `apply`, `schedule`: do not run them with `--write` unless the user asks.
- No AI tool may appear as author, committer or co-author. After a fresh clone,
  run `git config core.hooksPath .githooks`, so that the pre-push check works.
- Standard library only. Do not add a dependency without asking.
- Check: `uv run -m unittest discover tests`
