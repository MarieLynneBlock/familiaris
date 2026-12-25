# ![Familiaris. Who is walking whom?](.github/assets/banner.png)

A personal feedback loop for working with AI. It captures how you use your
agents, points at one habit worth changing, and checks whether the change helped.
It also asks what the work does to you: what do you still know a month later?

## Start

Needs [uv](https://docs.astral.sh/uv/). There are no other dependencies.

```bash
uv run familiaris.py review
```

This reads the AI logs already on your computer and compares the last seven
days with the seven before.

## The loop

| Step | Command | What happens |
|---|---|---|
| Capture | `collect` | Reads the logs. `diary`, `review` and `verdict` do this for you |
| Reflect | `note` | Asks a few short questions about what you just did |
| Look back | `diary` | Shows each day: how much AI you used, with which tools, and your notes |
| Look | `review` | Shows the figures and at most three patterns worth trying |
| Change | `try brief-first` | Starts a 14-day trial of one pattern |
| Implement | `apply` | Puts the pattern in your agent's instructions |
| Judge | `verdict`, then `verdict keep` or `verdict drop` | Compares the trial with the same number of days before it |
| Remember | `recall` | Asks your own questions back after 30 days |

Put `uv run familiaris.py` in front of each command. `patterns` lists everything
you can try. Only one trial runs at a time, or you cannot tell what helped.

`apply` shows the change first and saves it only with `--write`. It touches only
the text between its own markers. The default file is `~/.claude/CLAUDE.md`; use
`--to` for another one:

```bash
uv run familiaris.py apply --to ~/.copilot/copilot-instructions.md --write
```

After a `verdict drop`, run `apply` again to take the instruction out.

## Let it run by itself

On macOS, this collects every day at 17:00, writes a review once a week and
sends a notification when something is waiting for you:

```bash
uv run familiaris.py schedule           # shows what it would install
uv run familiaris.py schedule --write   # installs it
uv run familiaris.py schedule --remove
```

Collect regularly: tools may clean up old logs, and what is gone cannot be
counted. What was collected stays.

Notes, recall and verdicts are not automated. Those are the parts you have to
do yourself.

## The experiment

Each note records who did the work: me, together or the agent. A month later,
`recall` asks the question you left for yourself, without AI. The review then
shows how much you remembered for each of the three. It is one person and a few
notes, so it is a hint and not proof.

## What it reads

| Tool | Where |
|---|---|
| Claude Code | `~/.claude/projects/` |
| Copilot CLI | `~/.copilot/session-state/` |
| Copilot Chat in VS Code | the `chatSessions` folders in VS Code's user data |

These log formats belong to the tools and can change without notice. Logs that
cannot be read are counted and reported.

## Privacy

Everything stays on your computer, in `~/.familiaris`, outside this repository.
The one exception is `diary.md`: `diary` writes it in this folder so that you can
read it in your editor. Git ignores it. Each run replaces it; use `--days 365` to
look back further.
Set `FAMILIARIS_HOME` to use another folder.

From the logs it keeps, per prompt: the tool, session number, time, number of
words, and whether it opened a session, looked like a correction or was stopped.
The text is read to work that out and is not stored. Neither are project names or
paths. Your own notes are stored as you write them.

## How far to trust the figures

- Corrections are guessed from the first words of a prompt, in English, Dutch
  and French. Many are missed.
- Sessions started in a temporary folder are left out, because those are
  usually scripted tests. Other scripted sessions may still be counted.
- Under 10 cases, no percentage is shown.
- The lines in the patterns, such as 40%, are starting guesses. Change them.
- A trial compares two periods. Different work in those weeks can also explain
  a difference.

## Add a pattern

One TOML file in `patterns/` is one pattern:

```toml
title = "Brief first"
why = "What goes wrong without it."
you = "What you do differently."
agent = "What your agent does differently. Leave out if only you change."
metric = "thin_openers"
above = 40
```

`above` is the percentage from which the review suggests it. The metrics are
listed at the top of `familiaris.py`.

## Work on it

```bash
git config core.hooksPath .githooks       # once per clone
uv run -m unittest discover tests
```

The hook stops a push when a commit lists Claude or Copilot as a contributor.
