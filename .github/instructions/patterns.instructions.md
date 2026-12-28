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
- `you` starts with one if-then sentence: when it applies, and what to do then. It is also the text of
  the weekly notification and of the dashboard, so it has to make sense on its own.
- `why` and `you` are short and plain. No blame, and no claim that a pattern works:
  the trial decides that.
- The weekly run can start a trial of a pattern by itself. Only add one that is safe to try unasked.
- Patterns may share a metric, but only the one furthest over its line is suggested. A
  pattern that was judged is not suggested again.
- Do not rename a pattern file. Trials remember its name, so its verdict would no
  longer count.
- Never base a pattern or its example on the user's own figures or diary.
