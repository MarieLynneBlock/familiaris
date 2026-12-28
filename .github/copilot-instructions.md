# Familiaris

The full instructions are in [AGENTS.md](../AGENTS.md). Read that file before
you start, unless it is already in your context. It lists which file in
[instructions/](instructions/) to read for each task.

The critical rules, for tools that cannot open it:

- This book has its own git repository and GitHub remote. Commit and push from this
  folder only, and never add it to the parent `bibliotheca` repository.
- This repository is public. Never put the user's diary, figures or real logs in
  it, or anything derived from them. Do not open `~/.familiaris` or
  `diary.md` unless asked. `diary.md` is private and ignored by git: never commit it.
- Store counts, times and well-known model names only. Never store or print prompt text, file paths or
  project names from the logs. Tests use made-up logs.
- Do not run `apply` or `schedule` with `--write` unless asked. Nor `try`, `verdict` or `daily` on the
  user's data: they change the trials.
- An installed schedule runs the code in this folder every day. Do not leave it broken.
- Python standard library only.
- Do not commit or push unless asked. No AI attribution in commits or pull
  requests.
- Check: `uv run -m unittest discover tests`
