---
description: How to test without touching real logs or the diary. Read before changing tests or running a familiaris command to try it out.
applyTo: "tests/**/*.py"
---

# Tests

- Run: `uv run -m unittest discover tests`. Standard library `unittest` only.
- Every log is made up. Never copy a real one, not even shortened or anonymised.
- Tests that use the database or a command extend `Case`. It points `HOME` and
  `FAMILIARIS_HOME` to a temporary folder.
- A test that runs `daily` replaces `subprocess.run`, or it sends a real notification.
- Use fixed times, such as `NOON`, where the code lets you pass one.
- A change to what is stored must keep
  `test_no_text_is_stored_and_collecting_twice_adds_nothing` passing. Do not
  weaken it.

## Trying a command by hand

Every command opens the diary, and `collect`, `diary`, `chart`, `review`,
`verdict` and `daily` also read the real logs. Use an empty home folder instead:

```bash
tmp=$(mktemp -d)
HOME="$tmp" FAMILIARIS_HOME="$tmp/data" .venv/bin/python familiaris.py review
```

Add `--no-open` to `chart`, or it opens a browser.
If `.venv` does not exist, run the tests first; `uv` creates it.
Do not try out `schedule --write` or `schedule --remove` this way: they change the
real macOS schedule. Nor `diary`: it replaces the real `diary.md`.
Nor `daily`: it sends a real notification, also with an empty home.
