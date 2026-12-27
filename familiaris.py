"""Familiaris: a personal feedback loop for working with AI.

collect -> note -> review -> try -> verdict -> apply, and a recall check a month later.
Only counts, times and well-known model names are taken from the AI logs. Prompt text is read in memory and never stored.
"""

import argparse
import difflib
import json
import math
import os
import plistlib
import re
import sqlite3
import subprocess
import sys
import tomllib
import webbrowser
from collections import defaultdict
from datetime import datetime, timedelta
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIARY = ROOT / "diary.md"  # private, and in .gitignore
DAY = 86400

# Starting guesses, not science. Change them here.
THIN_WORDS = 12          # an opening prompt shorter than this is "thin"
LONG_SESSION = 25        # prompts in one session
STRETCH_GAP = 30 * 60    # a pause longer than this ends a stretch
LONG_STRETCH = 2 * 3600
LATE_FROM, LATE_UNTIL = 22, 6
ENOUGH = 10              # below this many cases, a percentage says nothing
RECALL_AFTER = 30        # days
CHART_DAYS = 30

TOKENS = ("input", "cache_read", "cache_5m", "cache_1h", "output")
CREDIT = 0.01  # dollars per GitHub AI credit

METRICS = {  # every one of these is a percentage where lower is better
    "thin_openers": f"Sessions opened with under {THIN_WORDS} words",
    "corrections": "Prompts that correct the agent (rough guess)",
    "stopped": "Prompts where you stopped or refused the agent",
    "long_sessions": f"Sessions with over {LONG_SESSION} prompts",
    "long_stretches": "Active days with over 2 hours without a break",
    "late": f"Prompts between {LATE_FROM}:00 and {LATE_UNTIL:02}:00",
    "agent_did_it": "Diary notes where the agent did the work",
}

# English, Dutch and French openings that usually mean "not like that".
CORRECTION = re.compile(
    r"\s*(no\b(?! (problem|worries|need|rush))|nope\b|wrong\b|undo\b|revert\b|not what\b"
    r"|that'?s (not|wrong)\b|that is (not|wrong)\b|i (said|meant|asked)\b|you (forgot|missed)\b"
    r"|nee\b|fout\b|dat is niet\b|dat klopt niet\b|ik (zei|bedoelde|vroeg)\b"
    r"|non\b|ce n'est pas\b|pas ça\b|j'ai (dit|demandé)\b)",
    re.IGNORECASE,
)
# Only this part of a model name is kept: a custom name can hold an account or a client.
MODEL = re.compile(
    r"claude-[a-z]+(?:[-.]\d{1,2})+(?!\d)|gemini-helium|\bauto$"
    r"|(?:gpt|gemini|grok|kimi|mai-code)-k?\d+(?:\.\d+)*o?(?![\w.])"
    r"(?:-(?:astra|carbon|codex|flash|hydrogen|luna|max|mini|nano|neon|pro|sol|terra)\b)*")
TAGGED = re.compile(r"<([a-zA-Z][\w-]*)\b[^>]*>.*?</\1>", re.DOTALL)


# --- Storage ---------------------------------------------------------------

def home() -> Path:
    path = Path(os.environ.get("FAMILIARIS_HOME", Path.home() / ".familiaris")).expanduser()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def open_db() -> sqlite3.Connection:
    path = home() / "familiaris.db"
    db = sqlite3.connect(path)
    path.chmod(0o600)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS prompts (
            id TEXT PRIMARY KEY, source TEXT, session TEXT, at REAL,
            words INTEGER, opener INTEGER, correction INTEGER, stopped INTEGER);
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY, at REAL, task TEXT, who TEXT, feel TEXT,
            question TEXT, answer TEXT, recalled TEXT, recalled_at REAL);
        CREATE TABLE IF NOT EXISTS trials (
            id INTEGER PRIMARY KEY, pattern TEXT, start REAL, days INTEGER,
            verdict TEXT, ended REAL);
        CREATE TABLE IF NOT EXISTS replies (
            id TEXT PRIMARY KEY, source TEXT, session TEXT, at REAL, model TEXT, fast INTEGER,
            input INTEGER, cache_read INTEGER, cache_5m INTEGER, cache_1h INTEGER, output INTEGER,
            credits REAL);
    """)
    if "credits" not in [column["name"] for column in db.execute("PRAGMA table_info(replies)")]:
        db.execute("ALTER TABLE replies ADD COLUMN credits REAL")
    return db


# --- Collect ---------------------------------------------------------------

def read_jsonl(path):
    with open(path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:  # a log that is still being written
                continue
            if isinstance(row, dict):
                yield row


def seconds(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def is_scripted(folder) -> bool:
    """Test runs start agents in a temporary folder. People rarely do."""
    return bool(re.match(r"(/private)?(/tmp|/var/folders|/var/tmp)(/|$)", folder or ""))


def measure(source, session, prompt_id, at, text):
    """Turn a prompt into figures. This is the only place that sees its text."""
    text = TAGGED.sub("", text).strip()  # context that the editor added
    if not text:
        return None
    return {"id": f"{source}:{prompt_id}", "source": source, "session": session, "at": at,
            "words": len(text.split()), "opener": 0,
            "correction": int(bool(CORRECTION.match(text))), "stopped": 0}


def read_claude(path):
    prompts = []
    for row in read_jsonl(path):
        if row.get("type") != "user" or row.get("isSidechain") or row.get("isMeta"):
            continue
        content = (row.get("message") or {}).get("content") or ""
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        blocks = [b for b in blocks if isinstance(b, dict)]
        text = "\n".join(b.get("text") or "" for b in blocks if b.get("type") == "text")
        results = [b for b in blocks if b.get("type") == "tool_result"]
        refused = any(b.get("is_error") and "user doesn't want to proceed" in str(b.get("content"))
                      for b in results)
        if refused or text.startswith("[Request interrupted by user"):
            if prompts:
                prompts[-1]["stopped"] = 1
            continue
        origin = row.get("origin")
        kind = origin.get("kind") if isinstance(origin, dict) else None
        if (results or row.get("isCompactSummary") or row.get("promptSource") == "system"
                or kind not in (None, "human") or is_scripted(row.get("cwd"))
                or str(row.get("entrypoint")).startswith("sdk-")):
            continue
        prompt = measure("claude-code", row.get("sessionId"), row.get("uuid"),
                         seconds(row["timestamp"]), text)
        if prompt:
            prompts.append(prompt)
    return prompts


def usage(source, session, number, at, model, **values):
    """One row of tokens. `credits` is what Copilot logged as the price, if it did."""
    name = MODEL.search(str(model or "").lower())
    name = name.group() if name else "other"
    if name.startswith("claude-"):
        name = name.replace(".", "-")  # Copilot writes claude-opus-5.5
    return ({"id": f"{source}:{number}", "source": source, "session": session, "at": at, "model": name,
             "fast": 0, "credits": None} | dict.fromkeys(TOKENS, 0) | values)


def read_claude_replies(path):
    """Tokens per reply, subagents included. A log repeats a reply for each part of it."""
    replies, folder = {}, None
    for row in read_jsonl(path):
        folder = folder or row.get("cwd")
        if is_scripted(folder):
            return []
        message = row.get("message") or {}
        if (row.get("type") != "assistant" or str(row.get("entrypoint")).startswith("sdk-")
                or not message.get("usage") or message.get("model") == "<synthetic>"):
            continue
        spent = message["usage"]
        written = spent.get("cache_creation_input_tokens") or 0
        hour = (spent.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
        reply = usage("claude-code", row.get("sessionId"), message["id"], seconds(row["timestamp"]),
                      message.get("model"), fast=int(spent.get("speed") == "fast"),
                      input=spent.get("input_tokens") or 0,
                      cache_read=spent.get("cache_read_input_tokens") or 0,
                      cache_5m=max(0, written - hour), cache_1h=hour, output=spent.get("output_tokens") or 0)
        known = replies.setdefault(reply["id"], reply)
        for key in TOKENS:  # the first parts can be written before the count is final
            known[key] = max(known[key], reply[key])
    return list(replies.values())


def read_copilot(path):
    prompts = []
    for row in read_jsonl(path):
        data = row.get("data") or {}
        if row.get("type") == "session.start" and is_scripted((data.get("context") or {}).get("cwd")):
            return []
        denied = (row.get("type") == "permission.completed"
                  and (data.get("result") or {}).get("kind") == "denied-interactively-by-user")
        if row.get("type") == "abort" or denied:
            if prompts:
                prompts[-1]["stopped"] = 1
        elif (row.get("type") == "user.message" and not row.get("agentId")
              and data.get("source") in (None, "user") and not data.get("isAutopilotContinuation")):
            prompt = measure("copilot-cli", path.parent.name, row.get("id"),
                             seconds(row["timestamp"]), data.get("content") or "")
            if prompt:
                prompts.append(prompt)
    return prompts


def read_copilot_usage(path):
    """Copilot CLI logs the tokens per model when a session closes. The totals go on after a
    resume, so each row holds what was added since the last time."""
    out, before, session, closed = [], {}, path.parent.name, 0
    for row in read_jsonl(path):
        data = row.get("data") or {}
        if row.get("type") == "session.start" and is_scripted((data.get("context") or {}).get("cwd")):
            return []
        if row.get("type") != "session.shutdown" or not data.get("modelMetrics"):
            continue
        totals = {}
        for model, metric in data["modelMetrics"].items():
            spent, nano = metric.get("usage") or {}, metric.get("totalNanoAiu")
            if nano is None and len(data["modelMetrics"]) == 1:
                nano = data.get("totalNanoAiu")
            read, written = spent.get("cacheReadTokens") or 0, spent.get("cacheWriteTokens") or 0
            totals[model] = {"input": max(0, (spent.get("inputTokens") or 0) - read - written),
                             "cache_read": read, "cache_5m": written, "output": spent.get("outputTokens") or 0,
                             "credits": None if nano is None else nano / 1e9}
        if any(totals.get(model, {}).get(key, 0) < old[key]
               for model, old in before.items() for key in ("cache_read", "cache_5m", "output")):
            before = {}  # lower than before, so this count started again
        for place, (model, total) in enumerate(totals.items()):
            old = before.get(model) or dict.fromkeys(total, 0)
            added = {key: None if None in (value, old[key]) else max(0, value - old[key])
                     for key, value in total.items()}
            if any(added.values()):
                out.append(usage("copilot-cli", session, f"{session}:{closed}:{place}",
                                 seconds(row["timestamp"]), model, **added))
        before, closed = totals, closed + 1
    return out


def read_vscode_requests(path):
    """VS Code stores a chat as a start state (0), then sets (1) and pushes (2)."""
    requests, session = [], path.stem
    for row in read_jsonl(path):
        kind, key, value = row.get("kind"), row.get("k") or [], row.get("v")
        if kind == 0:
            requests, session = list(value.get("requests") or []), value.get("sessionId", session)
        elif kind == 2 and key == ["requests"]:
            if row.get("i") is not None:
                del requests[row["i"]:]
            requests.extend(value or [])
        elif (kind == 1 and len(key) == 3 and key[0] == "requests"
              and isinstance(key[1], int) and key[1] < len(requests)):
            requests[key[1]][key[2]] = value
    return session, requests


def read_vscode_usage(path):
    """Only the output is complete: the input that VS Code saves is that of the last call."""
    session, requests = read_vscode_requests(path)
    return [usage("vscode-chat", session, r["requestId"], r["timestamp"] / 1000, r.get("modelId"),
                  output=r.get("completionTokens") or 0, credits=r.get("copilotCredits"))
            for r in requests
            if r.get("timestamp") and (r.get("completionTokens") or r.get("copilotCredits") is not None)]


def read_vscode(path):
    session, requests = read_vscode_requests(path)
    prompts = []
    for request in requests:
        if request.get("isSystemInitiated") or not request.get("timestamp"):
            continue
        message = request.get("message") or {}
        text = message if isinstance(message, str) else message.get("text") or ""
        prompt = measure("vscode-chat", session, request.get("requestId"),
                         request["timestamp"] / 1000, text)
        if prompt:
            prompt["stopped"] = int((request.get("modelState") or {}).get("value") == 2)
            prompts.append(prompt)
    return prompts


def code_folder():
    return Path.home() / ("Library/Application Support/Code/User" if sys.platform == "darwin"
                          else ".config/Code/User")


def sources():
    user, code = Path.home(), code_folder()
    return [
        ("claude-code", read_claude, (user / ".claude/projects").glob("*/*.jsonl")),
        ("copilot-cli", read_copilot, (user / ".copilot/session-state").glob("*/events.jsonl")),
        ("vscode-chat", read_vscode, code.glob("workspaceStorage/*/chatSessions/*.jsonl")),
        ("vscode-chat", read_vscode, code.glob("globalStorage/emptyWindowChatSessions/*.jsonl")),
    ]


def usage_sources():
    user, code = Path.home(), code_folder()
    return [
        ("claude-code", read_claude_replies, (user / ".claude/projects").glob("*/*.jsonl")),
        ("claude-code", read_claude_replies, (user / ".claude/projects").glob("*/*/subagents/**/*.jsonl")),
        ("copilot-cli", read_copilot_usage, (user / ".copilot/session-state").glob("*/events.jsonl")),
        ("vscode-chat", read_vscode_usage, code.glob("workspaceStorage/*/chatSessions/*.jsonl")),
        ("vscode-chat", read_vscode_usage, code.glob("globalStorage/emptyWindowChatSessions/*.jsonl")),
    ]


def collect(db):
    found, replies, skipped = defaultdict(int), defaultdict(int), set()
    for source, reader, paths in sources():
        found[source] += 0
        for path in paths:
            try:
                prompts = reader(path)
            except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
                skipped.add(path)  # never print the content of a log
                print(f"  skipped one {source} log: {type(error).__name__}", file=sys.stderr)
                continue
            if prompts:
                min(prompts, key=lambda p: p["at"])["opener"] = 1
            db.executemany(
                "INSERT OR REPLACE INTO prompts VALUES "
                "(:id, :source, :session, :at, :words, :opener, :correction, :stopped)", prompts)
            found[source] += len(prompts)
    for source, reader, paths in usage_sources():
        for path in paths:
            try:
                rows = reader(path)
            except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
                skipped.add(path)
                print(f"  skipped the tokens in one {source} log: {type(error).__name__}", file=sys.stderr)
                continue
            # A branched session copies earlier replies. The first session that had them keeps them.
            db.executemany(
                "INSERT INTO replies (id, source, session, at, model, fast, input, cache_read, cache_5m, "
                "cache_1h, output, credits) VALUES (:id, :source, :session, :at, :model, :fast, :input, "
                ":cache_read, :cache_5m, :cache_1h, :output, :credits) ON CONFLICT(id) DO UPDATE SET "
                "credits = COALESCE(excluded.credits, credits), "
                + ", ".join(f"{key} = max({key}, excluded.{key})" for key in TOKENS), rows)
            replies[source] += len(rows)
    db.commit()
    return found, replies, len(skipped)


# --- Figures ---------------------------------------------------------------

def figures(db, start, end):
    """Return counts, and per metric (percentage, number of cases)."""
    rows = db.execute("SELECT * FROM prompts WHERE at >= ? AND at < ? ORDER BY at",
                      (start, end)).fetchall()
    notes = db.execute("SELECT who FROM notes WHERE at >= ? AND at < ?", (start, end)).fetchall()
    sessions, days, stretch, previous = defaultdict(int), {}, 0, None
    for row in rows:
        sessions[row["session"]] += 1
        stretch = stretch + row["at"] - previous if previous and row["at"] - previous <= STRETCH_GAP else 0
        previous = row["at"]
        day = datetime.fromtimestamp(row["at"]).date()
        days[day] = max(days.get(day, 0), stretch)

    def share(hits, items):
        items = list(items)
        return (100 * sum(map(bool, map(hits, items))) / len(items) if items else 0, len(items))

    def is_late(row):
        hour = datetime.fromtimestamp(row["at"]).hour
        return hour >= LATE_FROM or hour < LATE_UNTIL

    return {"prompts": len(rows), "sessions": len(sessions), "active days": len(days)}, {
        "thin_openers": share(lambda r: r["words"] < THIN_WORDS, (r for r in rows if r["opener"])),
        "corrections": share(lambda r: r["correction"], rows),
        "stopped": share(lambda r: r["stopped"], rows),
        "long_sessions": share(lambda n: n > LONG_SESSION, sessions.values()),
        "long_stretches": share(lambda s: s > LONG_STRETCH, days.values()),
        "late": share(is_late, rows),
        "agent_did_it": share(lambda n: n["who"] == "agent", notes),
    }


def load_prices():
    return tomllib.loads((ROOT / "prices.toml").read_text(encoding="utf-8"))


def cost(reply, prices):
    """Dollars: the credits that Copilot logged, else the tokens at API prices, else None."""
    if reply["credits"] is not None:
        return reply["credits"] * CREDIT
    if reply["source"] == "vscode-chat":  # its input tokens are not known
        return None
    price = prices["models"].get(reply["model"])
    if not price:
        return None
    if reply["source"] == "claude-code" and tokens_in([reply]) > 100_000:  # the others hold totals
        price = price.get("over_100k", price)
    dollars = (price["input"] * (reply["input"] + 1.25 * reply["cache_5m"] + 2 * reply["cache_1h"])
               + price["cache_read"] * reply["cache_read"] + price["output"] * reply["output"]) / 1e6
    return dollars * (prices["fast"] if reply["fast"] else 1)


def tokens_in(replies):
    return sum(r["input"] + r["cache_read"] + r["cache_5m"] + r["cache_1h"] for r in replies)


def tokens_out(replies):
    return sum(r["output"] for r in replies)


def short(number):
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if number >= size:
            return f"{number / size:.1f}{unit}"
    return str(number)


def show_cost(replies, prices, per_session=False):
    """The estimate. A plus means that some of the cost is not known."""
    costs = [cost(r, prices) for r in replies]
    known = [c for c in costs if c is not None]
    if not known:
        return "not known" if costs else "-"
    share = len({r["session"] for r, c in zip(replies, costs) if c is not None}) if per_session else 1
    return f"${sum(known) / share:.2f}{'+' if len(known) < len(costs) else ''}"


def show_usage(replies, prices):
    return (f"{short(tokens_in(replies))} tokens in, {short(tokens_out(replies))} out, "
            f"estimate {show_cost(replies, prices)} ({', '.join(sorted({r['model'] for r in replies}))})")


def replies_between(db, start, end):
    return db.execute("SELECT * FROM replies WHERE at >= ? AND at < ? ORDER BY at", (start, end)).fetchall()


def grouped(replies, key):
    groups = defaultdict(list)
    for reply in replies:
        groups[reply[key]].append(reply)
    return groups


def cost_gaps(replies, prices):
    """Why some of the cost is missing, as sentences."""
    missing = [r for r in replies if cost(r, prices) is None]
    models = sorted({r["model"] for r in missing if r["source"] != "vscode-chat"})
    out = [f"No price in `prices.toml`: {', '.join(models)}."] if models else []
    if any(r["source"] == "vscode-chat" for r in missing):
        out.append("Some VS Code chats have no logged cost.")
    return out


def usage_text(db, days, now):
    """The review's part about tokens. Empty when there are none."""
    prices = load_prices()
    periods = [replies_between(db, now - days * DAY, now),
               replies_between(db, now - 2 * days * DAY, now - days * DAY)]
    if not any(periods):
        return []

    def line(label, value):
        return f"| {label} | " + " | ".join(value(p) if p else "-" for p in periods) + " |"

    out = ["", "## Tokens and cost", "", "| | Now | Before |", "|---|---|---|",
           line("Tokens in, cache included", lambda p: short(tokens_in(p))),
           line("Tokens out", lambda p: short(tokens_out(p))),
           line("Estimated cost", lambda p: show_cost(p, prices)),
           line("Estimated cost per session", lambda p: show_cost(p, prices, per_session=True))]
    for key, title in (("source", "Tool"), ("model", "Model")):
        groups = grouped(periods[0], key)
        if groups:
            out += ["", f"| {title}, now | Tokens in | Tokens out | Estimated cost |", "|---|---|---|---|"]
            out += [f"| {name} | {short(tokens_in(rows))} | {short(tokens_out(rows))} | {show_cost(rows, prices)} |"
                    for name, rows in sorted(groups.items(), key=lambda g: tokens_out(g[1]), reverse=True)]
    out += ["", "The cost is what Copilot logged in credits, or else an estimate from API prices checked on "
            f"{prices['checked']:%d %b %Y}. On a subscription this is not what you pay.",
            *cost_gaps([r for p in periods for r in p], prices)]
    return out


def show(value):
    percentage, cases = value
    return f"{percentage:.0f}% of {cases}" if cases >= ENOUGH else f"too few ({cases})"


def load_patterns():
    patterns = {}
    for path in sorted((ROOT / "patterns").glob("*.toml")):
        pattern = tomllib.loads(path.read_text(encoding="utf-8"))
        missing = {"title", "why", "you", "metric", "above"} - pattern.keys()
        if missing or pattern["metric"] not in METRICS:
            sys.exit(f"{path.name}: {'missing ' + ', '.join(sorted(missing)) if missing else 'unknown metric'}")
        patterns[path.stem] = pattern
    return patterns


# --- Review ----------------------------------------------------------------

def date(at):
    return datetime.fromtimestamp(at).strftime("%d %b %Y")


def open_trial(db):
    return db.execute("SELECT * FROM trials WHERE verdict IS NULL").fetchone()


def due_recalls(db, now):
    return db.execute("SELECT * FROM notes WHERE question != '' AND recalled IS NULL AND at <= ? "
                      "ORDER BY at", (now - RECALL_AFTER * DAY,)).fetchall()


def compare_trial(db, trial, pattern, now):
    span = trial["days"] * DAY
    before = figures(db, trial["start"] - span, trial["start"])[1][pattern["metric"]]
    after = figures(db, trial["start"], min(now, trial["start"] + span))[1][pattern["metric"]]
    text = f"{METRICS[pattern['metric']]}: {show(before)} before, {show(after)} during."
    if min(before[1], after[1]) < ENOUGH:
        text += " Too few cases to say anything."
    return text


def review_text(db, days, now):
    patterns = load_patterns()
    counts, current = figures(db, now - days * DAY, now)
    earlier_counts, earlier = figures(db, now - 2 * days * DAY, now - days * DAY)
    out = [f"# Review, {date(now)}", "", f"The last {days} days, next to the {days} days before.", "",
           "| | Now | Before |", "|---|---|---|"]
    out += [f"| {name.capitalize()} | {counts[name]} | {earlier_counts[name]} |" for name in counts]
    out += [f"| {label} | {show(current[key])} | {show(earlier[key])} |" for key, label in METRICS.items()]
    out += usage_text(db, days, now)

    out += ["", "## Worth trying", ""]
    kept = {r["pattern"] for r in db.execute("SELECT pattern FROM trials WHERE verdict = 'keep'")}
    hits = [(current[p["metric"]][0] / p["above"], name, p) for name, p in patterns.items()
            if name not in kept and current[p["metric"]][1] >= ENOUGH
            and current[p["metric"]][0] > p["above"]]
    for _, name, pattern in sorted(hits, key=lambda hit: hit[0], reverse=True)[:3]:
        out += [f"- **{pattern['title']}** (`{name}`): {show(current[pattern['metric']])}, "
                f"the line is {pattern['above']}%. {pattern['you']}"]
    if not hits:
        out.append("Nothing stands out.")

    out += ["", "## Open", ""]
    trial = open_trial(db)
    if trial and trial["pattern"] in patterns:
        end = trial["start"] + trial["days"] * DAY
        state = "ready for `verdict`" if now >= end else f"runs until {date(end)}"
        out.append(f"- Trial `{trial['pattern']}` {state}. "
                   + compare_trial(db, trial, patterns[trial["pattern"]], now))
    recalls = due_recalls(db, now)
    if recalls:
        out.append(f"- Questions waiting for `recall`: {len(recalls)}.")
    if not (trial or recalls):
        out.append("Nothing is waiting.")

    results = db.execute("SELECT who, COUNT(*) AS n, SUM(recalled = 'yes') AS yes FROM notes "
                         "WHERE recalled IS NOT NULL GROUP BY who").fetchall()
    if results:
        out += ["", "## What stayed after a month", "", "| Who did the work | Remembered |", "|---|---|"]
        out += [f"| {r['who']} | {r['yes']} of {r['n']} |" for r in results]
    return "\n".join(out) + "\n"


def save_review(text, now):
    folder = home() / "reviews"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / f"{datetime.fromtimestamp(now):%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


# --- Diary -----------------------------------------------------------------

def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def diary_text(db, days, now):
    """One entry per day, newest first. Answers stay hidden, or `recall` would be pointless."""
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    start = (today - timedelta(days=days - 1)).timestamp()
    prompts, events = defaultdict(list), defaultdict(list)
    replies, prices = defaultdict(list), load_prices()
    tools = dict.fromkeys((name for name, _, _ in sources()), 0)

    def day(at):
        return datetime.fromtimestamp(at).date()

    for row in db.execute("SELECT * FROM prompts WHERE at >= ? AND at <= ? ORDER BY at", (start, now)):
        prompts[day(row["at"])].append(row)
        tools[row["source"]] = tools.get(row["source"], 0) + 1
    for reply in replies_between(db, start, now):
        replies[day(reply["at"])].append(reply)
    for note in db.execute("SELECT * FROM notes WHERE at >= ? AND at <= ?", (start, now)):
        events[day(note["at"])].append(
            (note["at"], f"{note['task'] or 'Untitled note'} (by: {note['who']}, felt: {note['feel']})"))
    for note in db.execute("SELECT * FROM notes WHERE recalled_at >= ? AND recalled_at <= ?", (start, now)):
        events[day(note["recalled_at"])].append(
            (note["recalled_at"], f"Recalled \"{note['question']}\": {note['recalled']}"))
    for trial in db.execute("SELECT * FROM trials"):
        if start <= trial["start"] <= now:
            events[day(trial["start"])].append((trial["start"], f"Started trial `{trial['pattern']}`"))
        if trial["ended"] and start <= trial["ended"] <= now:
            events[day(trial["ended"])].append(
                (trial["ended"], f"Judged trial `{trial['pattern']}`: {trial['verdict']}"))

    out = [f"# Diary, {date(start)} to {date(now)}", "",
           f"AI used on {len(prompts)} of {plural(days, 'day')}. Prompts per tool: "
           + ", ".join(f"{name} {count}" for name, count in tools.items()) + "."]
    if replies:
        total = [r for rows in replies.values() for r in rows]
        out += ["", f"Tokens and cost: {show_usage(total, prices)}. "
                "On a subscription this is not what you pay."]
    busiest = max(map(len, prompts.values()), default=0)
    for when in sorted(prompts.keys() | replies.keys() | events.keys(), reverse=True):
        out += ["", f"## {when:%a %d %b %Y}", ""]
        rows = prompts.get(when)
        if rows:
            first, last = (datetime.fromtimestamp(r["at"]).strftime("%H:%M") for r in (rows[0], rows[-1]))
            used = ", ".join(sorted({r["source"] for r in rows}))
            bar = "█" * max(1, round(20 * len(rows) / busiest))
            out += [f"{bar} {plural(len(rows), 'prompt')} in "
                    f"{plural(len({r['session'] for r in rows}), 'session')}, {first} to {last} ({used})"]
        elif when not in replies:
            out.append("No AI use collected.")
        if when in replies:
            sessions = defaultdict(list)
            for reply in replies[when]:
                sessions[reply["session"]].append(reply)
            out += [""] if rows else []
            out.append(f"Tokens and cost: {show_usage(replies[when], prices)}")
            if len(sessions) > 1:
                out.append("")
                for session, used in sessions.items():
                    asked = sum(r["session"] == session for r in rows or [])
                    out.append(f"- {used[0]['source']}, tokens from {datetime.fromtimestamp(used[0]['at']):%H:%M}, "
                               f"{plural(asked, 'prompt')}: {show_usage(used, prices)}")
        if when in events:
            out.append("")
            out += [f"- {text}" for _, text in sorted(events[when])]
    if not (prompts or replies or events):
        out += ["", "Nothing here yet."]
    return "\n".join(out) + "\n"


# --- Chart -----------------------------------------------------------------

def ticks(top, whole):
    """Round axis values from 0 to at least `top`, in about four steps."""
    rough = max(top, 1 if whole else 0.01) / 4
    size = 10 ** math.floor(math.log10(rough))
    step = next(n * size for n in (1, 2, 5, 10) if n * size >= rough * 0.999)
    step = max(step, 1) if whole else step
    return [step * n for n in range(math.ceil(max(top, step) / step - 1e-9) + 1)]


def mark(shape, area, tip):
    """A bar with a larger, invisible area for the pointer and the keyboard."""
    x, y, width, height = area
    text = escape(tip, quote=True)
    return (f'<g>{shape}<rect class="hit" x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
            f'tabindex="0" role="img" aria-label="{text}" data-tip="{text}"/></g>')


def columns(items, form, whole=True, axis_form=None, night=()):
    """Columns as SVG. Items are (label, value, tip); only the highest one gets its value written out.
    The numbers in `night` get the colour of the night."""
    left, right, top, bottom, high = 72, 12, 24, 28, 220
    values = [value for _, value, _ in items]
    axis = ticks(max(values), whole)
    slot, plot = (760 - left - right) / len(items), high - top - bottom
    wide, floor, peak = min(24, slot - 2), high - bottom, values.index(max(values))
    out = [f'<svg viewBox="0 0 760 {high}">']
    for tick in axis:
        y = floor - plot * tick / axis[-1]
        out.append(f'<line class="{"grid" if tick else "base"}" x1="{left}" x2="{760 - right}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{(axis_form or form)(tick)}</text>')
    every = math.ceil(len(items) / 8)
    for number, (label, value, tip) in enumerate(items):
        tall, centre = plot * value / axis[-1], left + slot * (number + 0.5)
        y = floor - tall
        shape = (f'<rect class="column{" night" if number in night else ""}" x="{centre - wide / 2:.1f}" y="{y:.1f}" width="{wide:.1f}" height="{tall:.1f}"/>'
                 if value else "")
        out.append(mark(shape, (centre - slot / 2, top, slot, plot), tip))
        if value and number == peak:
            out.append(f'<text class="value" x="{centre:.1f}" y="{y - 6:.1f}" text-anchor="middle">{form(value)}</text>')
        if number % every == 0:
            out.append(f'<text x="{centre:.1f}" y="{high - 8}" text-anchor="middle">{escape(label)}</text>')
    return "".join(out) + "</svg>"


def bars(items, form):
    """Horizontal bars as SVG, each with its name and value."""
    left, row, room = 170, 34, 760 - 170 - 80
    most = max(value for _, value, _ in items) or 1
    out = [f'<svg viewBox="0 0 760 {row * len(items)}">']
    for number, (label, value, tip) in enumerate(items):
        y, wide = row * number, room * value / most
        shape = "".join(f'<rect class="{name}" x="{left}" y="{y + 8}" width="{width:.1f}" height="18"/>'
                        for name, width in (("track", room), ("bar", wide)))
        out.append(f'<text x="{left - 10}" y="{y + 22}" text-anchor="end">{escape(label)}</text>'
                   + mark(shape, (left, y, 760 - left, row), tip)
                   + f'<text class="value" x="{left + room + 6}" y="{y + 22}">{form(value)}</text>')
    return "".join(out) + "</svg>"


def section(whose, title, note, svg, head, rows):
    """One panel. `whose` is `you` or `familiar`, and sets its colour."""
    def cells(tag, values):
        return "<tr>" + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values) + "</tr>"

    return (f'<section class="{whose}"><h2>{escape(title)}</h2><p>{escape(note)}</p><div class="plot">{svg}</div>'
            f'<details><summary>Show as a table</summary><div class="table"><table>{cells("th", head)}'
            + "".join(cells("td", row) for row in rows) + "</table></div></details></section>")


def chart_html(db, days, now):
    """The figures as one page. Notes, questions and answers stay out of it."""
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    first = today - timedelta(days=days - 1)
    prompts = db.execute("SELECT * FROM prompts WHERE at >= ? AND at <= ? ORDER BY at",
                         (first.timestamp(), now)).fetchall()
    replies, prices = replies_between(db, first.timestamp(), now), load_prices()

    # One column per day, or per few days when that would not fit. The last one always ends today.
    size = 1 if days <= 62 else 7 if days <= 434 else math.ceil(days / 62)
    count = math.ceil(days / size)
    asked, used, hours = [0] * count, defaultdict(list), [0] * 24

    def place(at):
        return count - 1 - (today.date() - datetime.fromtimestamp(at).date()).days // size

    for row in prompts:
        asked[place(row["at"])] += 1
        hours[datetime.fromtimestamp(row["at"]).hour] += 1
    for reply in replies:
        used[place(reply["at"])].append(reply)

    def money(value):
        return f"${value:,.2f}"

    def round_money(value):
        return money(value) if value % 1 else f"${value:,.0f}"

    def total(rows):
        return sum(cost(r, prices) or 0 for r in rows)

    def ranked(rows, key):
        return sorted(grouped(rows, key).items(), key=lambda g: total(g[1]), reverse=True)

    spans = []
    for number in range(count):
        last = today - timedelta(days=size * (count - 1 - number))
        start = max(first, last - timedelta(days=size - 1))
        spans.append((f"{start:%d %b}", f"{start:%a %d %b %Y}" if size == 1 else f"{start:%d %b} to {last:%d %b %Y}"))

    out = [f'<h1 class="prompt">familiaris chart --days {days}</h1>'
           f"<p>{date(first.timestamp())} to {date(now)}, updated at {datetime.fromtimestamp(now):%H:%M}. Who is walking <em>whom</em>?</p>"
           '<p><span class="key you">you</span><span class="key familiar">your agents</span>'
           '<span class="key night">you, at night</span></p><main>']
    end = '</main><p class="prompt cursor"></p>'
    if not (prompts or replies):
        return "".join(out) + "<section><p>Nothing here yet.</p></section>" + end
    active = len({datetime.fromtimestamp(r["at"]).date() for r in prompts})
    tiles = [("you", "Prompts", f"{len(prompts):,}"), ("you", "Active days", f"{active} of {days}")]
    if replies:
        tiles += [("familiar", "Tokens out", short(tokens_out(replies))),
                  ("familiar", "Cost, estimate", show_cost(replies, prices))]
    out.append('<section class="wide"><h2>Totals</h2><div class="tiles">' + "".join(
        f'<div class="{whose}"><span>{name}</span><strong>{value}</strong></div>' for whose, name, value in tiles) + "</div></section>")

    per = "per day" if size == 1 else f"per {size} days"
    if prompts:
        out.append(section("you", f"Prompts {per}", "All tools together.", columns(
            [(label, n, f"{plural(n, 'prompt')}\n{span}") for (label, span), n in zip(spans, asked)], short),
            ["When", "Prompts"], [(span, n) for (_, span), n in zip(spans, asked)]))
        out.append(section("you", "Prompts by hour", f"Night is {LATE_FROM}:00 to {LATE_UNTIL:02}:00.", columns(
            [(f"{h:02}:00", n, f"{plural(n, 'prompt')}\n{h:02}:00 to {h:02}:59") for h, n in enumerate(hours)], short,
            night=[h for h in range(24) if h >= LATE_FROM or h < LATE_UNTIL]),
            ["Hour", "Prompts"], [(f"{h:02}:00", n) for h, n in enumerate(hours)]))
    if any(cost(r, prices) for r in replies):
        items = []
        for number, (label, span) in enumerate(spans):
            rows = used[number]
            lines = [line for key in ("source", "model")
                     for line in ["", *(f"{name}: {show_cost(group, prices)}" for name, group in ranked(rows, key))]]
            items.append((label, total(rows), "\n".join([money(total(rows)), span, *(lines if rows else [])])))
        out.append(section("familiar", f"Estimated cost {per}",
                           "Logged credits, or else API prices. On a subscription this is not what you pay.",
                           columns(items, money, whole=False, axis_form=round_money), ["When", "Estimated cost", "Tools", "Models"],
                           [(span, show_cost(used[n], prices), *(", ".join(name for name, _ in ranked(used[n], key)) or "-"
                                                                    for key in ("source", "model")))
                            for n, (_, span) in enumerate(spans)]))
        rows = ranked(replies, "model")
        priced = [(name, used) for name, used in rows if any(cost(r, prices) is not None for r in used)]
        out.append(section("familiar", "Estimated cost per model",
                           " ".join(cost_gaps(replies, prices)).replace("`", "") or "Subagents included.",
                           bars([(name, total(used), f"{money(total(used))}\n{name}\n{short(tokens_in(used))} tokens in, "
                                  f"{short(tokens_out(used))} out\n{', '.join(sorted({r['source'] for r in used}))}")
                                 for name, used in priced], money),
                           ["Model", "Tokens in", "Tokens out", "Estimated cost"],
                           [(name, short(tokens_in(used)), short(tokens_out(used)), show_cost(used, prices))
                            for name, used in rows]))
    return "".join(out) + end


# --- Apply -----------------------------------------------------------------

BEGIN, END = "<!-- familiaris:begin -->", "<!-- familiaris:end -->"


def with_block(text, instructions):
    """Replace only what is between the markers. No instructions means no block."""
    if (text.count(BEGIN), text.count(END)) not in ((0, 0), (1, 1)) or text.find(END) < text.find(BEGIN):
        raise ValueError("the familiaris markers in this file are damaged; repair them by hand")
    block = "\n".join([BEGIN, "## How I want to work with you", "",
                       *(f"- {line}" for line in instructions), END]) if instructions else ""
    if BEGIN in text:
        head, rest = text.split(BEGIN)
        tail = rest.split(END)[1]
        if block:
            return head + block + tail
        return head.rstrip("\n") + "\n" + tail.lstrip("\n") if head.strip() else tail.lstrip("\n")
    if not block:
        return text
    return (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"


def active_instructions(db):
    patterns = load_patterns()
    names = [r["pattern"] for r in db.execute(
        "SELECT DISTINCT pattern FROM trials WHERE verdict = 'keep' OR verdict IS NULL ORDER BY pattern")]
    return [patterns[n]["agent"] for n in names if n in patterns and patterns[n].get("agent")]


# --- Commands --------------------------------------------------------------

def ask(question, choices=None):
    while True:
        answer = input(f"{question}{' (' + '/'.join(choices) + ')' if choices else ''}\n> ").strip()
        if not choices or answer in choices:
            return answer


def cmd_collect(db, args, now):
    found, replies, skipped = collect(db)
    for source, count in found.items():
        print(f"{source}: {count} prompts, {replies[source]} records of tokens")
    if skipped:
        print(f"{skipped} logs could not be read. A tool may have changed its format.")


def cmd_note(db, args, now):
    task = ask("What did you work on?")
    who = ask("Who did the work?", ["me", "together", "agent"])
    feel = ask("How do you feel afterwards?", ["better", "same", "worse"])
    question = ask("One question your future self should be able to answer without AI. Empty to skip.")
    answer = ask("And the answer?") if question else ""
    db.execute("INSERT INTO notes (at, task, who, feel, question, answer) VALUES (?,?,?,?,?,?)",
               (now, task, who, feel, question, answer))
    db.commit()
    print(f"Noted. I will ask again after {date(now + RECALL_AFTER * DAY)}." if question else "Noted.")


def cmd_recall(db, args, now):
    due = due_recalls(db, now)
    if not due:
        print(f"Nothing to recall. Questions come back after {RECALL_AFTER} days.")
    for note in due:
        print(f"\nFrom {date(note['at'])}. No AI, no searching.")
        ask(note["question"])
        print(f"You wrote then: {note['answer']}")
        db.execute("UPDATE notes SET recalled = ?, recalled_at = ? WHERE id = ?",
                   (ask("Did you still know it?", ["yes", "partly", "no"]), now, note["id"]))
        db.commit()


def cmd_review(db, args, now):
    collect(db)
    text = review_text(db, args.days, now)
    print(text)
    print(f"Saved in {save_review(text, now)}")


def cmd_diary(db, args, now):
    collect(db)
    text = diary_text(db, args.days, now)
    print(text)
    DIARY.touch(mode=0o600)
    DIARY.chmod(0o600)
    DIARY.write_text(text, encoding="utf-8")
    print(f"Saved in {DIARY}")


def save_chart(db, days, now):
    page = (ROOT / "chart.html").read_text(encoding="utf-8")
    path = home() / "chart.html"
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text(page.replace("<!-- content -->", chart_html(db, days, now)), encoding="utf-8")
    return path


def cmd_chart(db, args, now):
    collect(db)
    path = save_chart(db, args.days, now)
    print(f"Saved in {path}")
    if not args.no_open:
        webbrowser.open(path.as_uri())


def cmd_patterns(db, args, now):
    for name, pattern in load_patterns().items():
        print(f"{name}\n  {pattern['title']}. {pattern['you']}")


def cmd_try(db, args, now):
    patterns, trial = load_patterns(), open_trial(db)
    if args.pattern not in patterns:
        sys.exit(f"Unknown pattern. Choose from: {', '.join(patterns)}")
    if trial:
        sys.exit(f"`{trial['pattern']}` is still running. One change at a time, or you cannot tell what helped.")
    db.execute("INSERT INTO trials (pattern, start, days) VALUES (?,?,?)", (args.pattern, now, args.days))
    db.commit()
    pattern = patterns[args.pattern]
    print(f"{pattern['title']}, until {date(now + args.days * DAY)}.\nYou: {pattern['you']}")
    if pattern.get("agent"):
        print(f"Your agent: {pattern['agent']}\nRun `apply` to put that in its instructions.")


def cmd_verdict(db, args, now):
    trial, patterns = open_trial(db), load_patterns()
    if not trial:
        sys.exit("No trial is running.")
    collect(db)
    if trial["pattern"] in patterns:
        print(compare_trial(db, trial, patterns[trial["pattern"]], now))
    if not args.verdict:
        print("Decide with `verdict keep` or `verdict drop`.")
        return
    end = trial["start"] + trial["days"] * DAY
    if now < end and not args.early:
        sys.exit(f"The trial runs until {date(end)}. Add --early to decide now.")
    db.execute("UPDATE trials SET verdict = ?, ended = ? WHERE id = ?", (args.verdict, now, trial["id"]))
    db.commit()
    print(f"`{trial['pattern']}`: {args.verdict}. Run `apply` to update your agent's instructions.")


def cmd_apply(db, args, now):
    path = Path(args.to).expanduser().resolve()
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        new = with_block(old, active_instructions(db))
    except ValueError as error:
        sys.exit(f"{path}: {error}")
    if new == old:
        print(f"{path} is up to date.")
        return
    print("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), str(path), str(path))))
    if not args.write:
        print("Nothing changed yet. Add --write to save this.")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    print("Saved.")


def cmd_daily(db, args, now):
    collect(db)
    save_chart(db, CHART_DAYS, now)
    saved = sorted((home() / "reviews").glob("*.md"))
    waiting = []
    if not saved or now - saved[-1].stat().st_mtime >= 7 * DAY:
        save_review(review_text(db, 7, now), now)
        waiting.append("a new review")
        trial = open_trial(db)
        if trial and now >= trial["start"] + trial["days"] * DAY:
            waiting.append("a trial to judge")
        if due_recalls(db, now):
            waiting.append("something to recall")
    if waiting:
        message = "Waiting for you: " + ", ".join(waiting) + "."
        print(message)
        if sys.platform == "darwin":
            subprocess.run(["osascript", "-e", f'display notification "{message}" with title "Familiaris"'],
                           check=False)


def cmd_schedule(db, args, now):
    if sys.platform != "darwin":
        sys.exit("Only macOS is supported. Elsewhere, run `familiaris.py daily` once a day from cron.")
    label = "local.familiaris.daily"
    path = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
    domain = f"gui/{os.getuid()}"
    if args.remove:
        subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], check=False)
        path.unlink(missing_ok=True)
        print("Removed.")
        return
    log = str(home() / "daily.log")
    job = plistlib.dumps({
        "Label": label,
        "ProgramArguments": [sys.executable, str(ROOT / "familiaris.py"), "daily"],
        "EnvironmentVariables": {"FAMILIARIS_HOME": str(home())},
        "StartCalendarInterval": {"Hour": 17, "Minute": 0},
        "StandardOutPath": log, "StandardErrorPath": log,
    })
    print(f"{path}\n\n{job.decode()}")
    if not args.write:
        print("Nothing installed yet. Add --write to run this every day at 17:00.")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], check=False, capture_output=True)
    path.write_bytes(job)
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True)
    print("Installed. Remove it with `schedule --remove`.")


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(prog="familiaris.py", description="A personal feedback loop for working with AI.")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, function, text):
        command = commands.add_parser(name, help=text)
        command.set_defaults(run=function)
        return command

    add("collect", cmd_collect, "read the local AI logs and keep only counts")
    add("note", cmd_note, "write a short diary note")
    add("review", cmd_review, "show the figures and what is worth trying").add_argument("--days", type=positive, default=7)
    add("diary", cmd_diary, "look back day by day").add_argument("--days", type=positive, default=14)
    chart = add("chart", cmd_chart, "see the figures as charts in your browser")
    chart.add_argument("--days", type=positive, default=CHART_DAYS)
    chart.add_argument("--no-open", action="store_true", help="only save the page")
    add("patterns", cmd_patterns, "list the changes you can try")
    trying = add("try", cmd_try, "start a trial of one pattern")
    trying.add_argument("pattern")
    trying.add_argument("--days", type=positive, default=14)
    verdict = add("verdict", cmd_verdict, "compare before and during, then keep or drop")
    verdict.add_argument("verdict", nargs="?", choices=["keep", "drop"])
    verdict.add_argument("--early", action="store_true")
    applying = add("apply", cmd_apply, "put tried and kept patterns in your agent's instructions")
    applying.add_argument("--to", default="~/.claude/CLAUDE.md")
    applying.add_argument("--write", action="store_true")
    add("recall", cmd_recall, "answer your own questions from a month ago")
    add("daily", cmd_daily, "collect, refresh the chart page, and review once a week (for the schedule)")
    schedule = add("schedule", cmd_schedule, "run `daily` automatically (macOS)")
    schedule.add_argument("--write", action="store_true")
    schedule.add_argument("--remove", action="store_true")

    args = parser.parse_args(argv)
    db = open_db()
    try:
        args.run(db, args, datetime.now().timestamp())
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped. Nothing half-finished was saved.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
