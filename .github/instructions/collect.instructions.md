---
description: How to read AI logs without keeping what is in them. Read before changing the readers, the storage or the metrics in familiaris.py.
applyTo: "familiaris.py"
---

# Reading the logs

- `measure` is where prompt text becomes figures. Return numbers from it, never
  the text or a part of it.
- Never store or print prompt text, file paths or project names. An error message
  names the source and the error type only, as `collect` does.
- A new column in `prompts` holds a count, a time or a yes/no. Existing databases
  keep their old columns: `CREATE TABLE IF NOT EXISTS` does not change them.
- `replies` holds token counts: per reply for Claude Code, per request for VS Code, and per
  closed session and model for Copilot CLI. The model name is the one text
  taken from a log, and only the part that `MODEL` matches. Store tokens
  and the credits that Copilot logged, never an estimate: `cost` makes that from
  `prices.toml` when it is shown.
- In `prompts`, count only what a person typed. Leave out subagents, tool results, system
  messages and scripted runs. In `replies`, subagents count and scripted runs do not.
- Keep prompt ids stable, so that collecting twice adds nothing.
- The log formats belong to the tools and change without notice. Skip and count
  a log you cannot read; do not guess what a field means. To learn a format,
  use made-up examples or ask the user. Do not open their real logs.

A new source needs a reader, a line in `sources` or `usage_sources`, a name in `TOOLS`, a colour and
bar patterns in `chart.html`, a test with a made-up log and a row in the README table "What it reads".

A new metric needs an entry in `METRICS` and one with the same key in `figures`.
It is a percentage where lower is better.

- `figures` also runs for one tool at a time. A metric about the whole day or about notes
  says nothing per tool: leave it out of `PER_TOOL`.
- Suggestions look back `HABIT_DAYS` and need `ENOUGH` cases. Count something that happens
  often enough, or the metric can never lead to a suggestion.
- A metric must work without notes where it can. The user wants the loop to run by itself.
