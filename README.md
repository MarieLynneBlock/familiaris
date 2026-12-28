# ![Familiaris. Who is walking whom?](.github/assets/banner.svg)

A personal feedback loop for working with AI. It captures how you use your
agents, points at one habit worth changing, and checks whether the change helped.
It also asks what the work does to you: what do you still know a month later?

## Start

Needs [uv](https://docs.astral.sh/uv/). There are no other dependencies.

```bash
uv run familiaris.py review
```

This reads the AI logs already on your computer and compares the last seven
days with the seven before. The habits and suggestions look back 28 days, because
one week often holds too few cases. The habits are also split by tool.

## The dashboard

```bash
uv run familiaris.py chart
```

![The chart page, styled like a terminal. At the top is the habit on trial, with what to do and a line chart per tool. Below it, a table compares prompts, active days, tokens and estimated cost for Claude Code, Copilot CLI and VS Code chat, followed by charts of prompts per day, prompts by hour, cost per day and cost per model.](.github/assets/dashboard.png)

*An example with made-up figures.*

The top shows the one habit to work on now: the running trial, or else the first
suggestion. It says what to do and how the habit changed over the last 12 weeks, whatever
`--days` is. A gap in a line means too few cases.

Each tool keeps its own colour in every chart, and the shaded hours are the night.
Point at a bar for the details, or open the table under a chart. Use `--days 90` to
look back further.

The page is always the same file, `~/.familiaris/chart.html`, so you can bookmark it.
It shows the time of its last update; run `chart` to refresh it.
`try` and `verdict` refresh it too, without reading the logs again.

## The loop

| Step | Command | What happens |
|---|---|---|
| Capture | `collect` | Reads the logs. `diary`, `chart`, `review` and `verdict` do this for you |
| Reflect | `note` | Asks a few short questions about what you just did |
| Look back | `diary` | Shows each day: how much AI you used, with which tools, what it would cost, and your notes |
| See | `chart` | Opens the dashboard, which compares your tools |
| Look | `review` | Shows the figures and at most three patterns worth trying |
| Change | `try brief-first` | Starts a 14-day trial of one pattern. The schedule can do this for you |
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

A trial remembers when `apply` first put its instruction in place, or found it there. If that never
happened, or came more than a day after the start, the result says so: it may show only what you
did yourself. It keeps the time, not the file, so it does not know which of your tools have it.

## Let it run by itself

On macOS, this collects every day at 17:00 and refreshes the dashboard. Once a week it
writes a review and sends a notification with the one thing to do now. When no trial is
open, it starts one with the first suggestion and tells you what to do. If your agent has a part in it,
a second notification asks you to run `apply`, each week until you do. Later it reminds you of
the trial and shows its result. You need no notes for this, and you do not have to open the review.

It also reminds you of the two steps that you do yourself. If you worked with AI in the last day and
wrote no note for three days, it asks for one, each day until you do. When a question has
waited a month, it tells you to run `recall`.

```bash
uv run familiaris.py schedule           # shows what it would install
uv run familiaris.py schedule --write   # installs it
uv run familiaris.py schedule --remove
```

Collect regularly: tools may clean up old logs, and what is gone cannot be
counted. What was collected stays.

Notes, recall and verdicts are not automated, apart from the reminders. Those are the parts
you have to do yourself. The next trial starts only after your verdict on the last one; to stop one you do not
want, use `verdict drop --early`. The schedule never changes your agent's instructions:
that takes `apply --write`.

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

## Tokens and cost

`diary`, `review` and `chart` show the tokens, models and estimated cost of your Claude
Code and Copilot sessions. Subagents count here, but not in the figures about your prompts.

- The cost is what Copilot logged in AI credits (one is $0.01). Where it logged none, and
  for Claude Code, it is what the tokens would cost through the API. On a subscription it
  is not what you pay. Extra charges, such as web searches, are left out.
- The prices are in `prices.toml`. Keep them up to date yourself. A new price also
  changes the estimates for past days.
- A plus, as in `$1.20+`, means that some of the cost is not known, for example because a
  model has no price.
- Most tokens in are usually the same conversation, read again from the cache at a
  low price. Tokens out say more about how much was made.
- Copilot CLI logs its tokens when a session closes. They count on that day, and a session
  that is still open or that crashed is missing.
- Copilot Chat in VS Code logs the tokens out for some chats and never all tokens in, so its
  tokens in show as not known. It has a cost only where VS Code logged the credits.

## Privacy

Everything stays on your computer, in `~/.familiaris`, outside this repository.
The one exception is `diary.md`: `diary` writes it in this folder so that you can
read it in your editor. Git ignores it. Each run replaces it; use `--days 365` to
look back further.
`chart` saves its page in `~/.familiaris` too. The page holds figures only, not your
notes, and loads nothing from the internet.
Set `FAMILIARIS_HOME` to use another folder.

From the logs it keeps, per prompt: the tool, session number, time, number of
words, and whether it opened a session, looked like a correction or was stopped.
Per reply, or per closed session in Copilot CLI: the tool, message and session number,
time, model, whether fast mode was on, token counts and credits. A model name that is
not well known is kept as `other`.
The text is read to work that out and is not stored. Neither are project names or
paths. Your own notes are stored as you write them.

## How far to trust the figures

- Corrections are guessed from the first words of a prompt, in English, Dutch
  and French. Many are missed.
- Sessions started in a temporary folder are left out, because those are
  usually scripted tests. Other scripted sessions may still be counted.
- Two corrections in a row count as a repeated correction. They may be about different
  things.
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

`above` is the percentage from which the review suggests it. The review shows one pattern
per metric at a time, and none that you judged before; you can still `try` those. The metrics are
listed at the top of `familiaris.py`.
