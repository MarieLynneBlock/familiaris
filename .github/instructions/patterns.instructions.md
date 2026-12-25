---
description: How to write a pattern, the habit changes that a trial tests. Read before adding or editing a file in patterns/.
applyTo: "patterns/*.toml"
---

# Patterns

One TOML file is one pattern, with one change. The fields are in the README under
"Add a pattern".

- `title`, `why`, `you`, `metric` and `above` are required.
- `metric` is a key of `METRICS` in `familiaris.py`. If none fits, ask before
  adding one.
- `above` is a starting guess. Do not present it as a finding.
- `agent` goes word for word into the user's agent instructions, in every project.
  Keep it to one line, written as the user speaking to the agent. Leave it out if
  only the user changes.
- `why` and `you` are short and plain. No blame, and no claim that a pattern works:
  the trial decides that.
- Do not rename a pattern file. Trials remember its name, so its verdict would no
  longer count.
- Never base a pattern or its example on the user's own figures or diary.
