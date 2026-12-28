# Familiaris

Read [README.md](README.md) first. It describes the loop and the commands.

## Always

- This repository is public. The user's diary and figures live in `~/.familiaris`.
  Never copy them, or anything derived from them, into this repository. The one
  exception is `diary.md`, which `diary` writes here and git ignores. Never
  commit it or take it out of `.gitignore`.
- Do not open `~/.familiaris` or `diary.md` unless the user asks. Running a
  command opens the diary too: see the tests file below for a safe way to try one.
- `collect` stores counts, times and well-known model names only. Never store or print prompt text,
  file paths, or project names from the logs.
- `apply`, `schedule`: do not run them with `--write` unless the user asks.
- `try`, `verdict` and `daily` change the user's trials, and `daily` can start one by itself. Do not
  run them on the user's data unless asked.
- An installed schedule runs `familiaris.py` from this folder every day at 17:00, uncommitted changes
  included. Do not leave the code broken.
- `daily` never changes agent instructions and never gives a verdict. Those stay with the user.
- No AI tool may appear as author, committer or co-author. After a fresh clone,
  run `git config core.hooksPath .githooks`, so that the pre-push check works.
- Do not commit or push unless asked.
- Standard library only. Do not add a dependency without asking.
- Check: `uv run -m unittest discover tests`

## Before you

Read the file for the task first. Not every tool loads these by itself.

| Before you | Read |
|---|---|
| Change the readers, storage or metrics | [collect.instructions.md](.github/instructions/collect.instructions.md) |
| Change the dashboard or its example image | [dashboard.instructions.md](.github/instructions/dashboard.instructions.md) |
| Add or edit a pattern | [patterns.instructions.md](.github/instructions/patterns.instructions.md) |
| Change tests, or run a command to try it | [tests.instructions.md](.github/instructions/tests.instructions.md) |
| Commit | [commits.instructions.md](.github/instructions/commits.instructions.md) |
| Create a branch | [branches.instructions.md](.github/instructions/branches.instructions.md) |
| Open or edit a pull request | [pull-requests.instructions.md](.github/instructions/pull-requests.instructions.md) |

The paths start at this repository's root, the folder that holds `familiaris.py`.

## About these files

Edit this file first. `.claude/CLAUDE.md` is a symlink to it, for Claude Code.
`.github/copilot-instructions.md` points here and repeats the critical rules, for
Copilot tools that do not read `AGENTS.md`. Rules for one topic go in
`.github/instructions/`, with a row in the table above.
