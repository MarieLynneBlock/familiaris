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
- Count only what a person typed. Leave out subagents, tool results, system
  messages and scripted runs.
- Keep prompt ids stable, so that collecting twice adds nothing.
- The log formats belong to the tools and change without notice. Skip and count
  a log you cannot read; do not guess what a field means. To learn a format,
  use made-up examples or ask the user. Do not open their real logs.

A new source needs a reader, a line in `sources`, a test with a made-up log and
a row in the README table "What it reads".

A new metric needs an entry in `METRICS` and one with the same key in `figures`.
It is a percentage where lower is better.
