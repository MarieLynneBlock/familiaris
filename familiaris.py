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
NOTE_AFTER = 3           # days without a note before `daily` asks for one
TRIAL_DAYS = 14
HABIT_DAYS = 28          # suggestions look back this far, because a week holds too few cases
CHART_DAYS = 30
TREND_WEEKS = 12
TREND_DAYS = 14          # each point of the trend looks back this far, as long as a normal trial

TOKENS = ("input", "cache_read", "cache_5m", "cache_1h", "output")
TOOLS = {"claude-code": "Claude Code", "copilot-cli": "Copilot CLI", "vscode-chat": "VS Code chat"}
CREDIT = 0.01  # dollars per GitHub AI credit

METRICS = {  # every one of these is a percentage where lower is better
    "thin_openers": f"Sessions opened with under {THIN_WORDS} words",
    "corrections": "Prompts that correct the agent (rough guess)",
    "repeated_corrections": "Sessions of 3 or more prompts with two corrections in a row (rough guess)",
    "stopped": "Prompts where you stopped or refused the agent",
    "long_sessions": f"Sessions with over {LONG_SESSION} prompts",
    "long_stretches": "Active days with over 2 hours without a break",
    "late": f"Prompts between {LATE_FROM}:00 and {LATE_UNTIL:02}:00",
    "agent_did_it": "Diary notes where the agent did the work",
}

PER_TOOL = [key for key in METRICS if key not in ("long_stretches", "agent_did_it")]  # those are about your whole day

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
            verdict TEXT, ended REAL, applied REAL);
        CREATE TABLE IF NOT EXISTS replies (
            id TEXT PRIMARY KEY, source TEXT, session TEXT, at REAL, model TEXT, fast INTEGER,
            input INTEGER, cache_read INTEGER, cache_5m INTEGER, cache_1h INTEGER, output INTEGER,
            credits REAL);
    """)
    if "credits" not in [column["name"] for column in db.execute("PRAGMA table_info(replies)")]:
        db.execute("ALTER TABLE replies ADD COLUMN credits REAL")
    if "applied" not in [column["name"] for column in db.execute("PRAGMA table_info(trials)")]:
        db.execute("ALTER TABLE trials ADD COLUMN applied REAL")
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

def figures(db, start, end, source=None):
    """Return counts, and per metric (percentage, number of cases). `source` limits the prompts to one tool."""
    rows = db.execute("SELECT * FROM prompts WHERE at >= ? AND at < ? AND source = COALESCE(?, source) ORDER BY at",
                      (start, end, source)).fetchall()
    notes = db.execute("SELECT who FROM notes WHERE at >= ? AND at < ?", (start, end)).fetchall()
    sessions, days, stretch, previous = defaultdict(int), {}, 0, None
    corrected, repeated = {}, set()  # per session: was the last prompt a correction, and were two in a row
    for row in rows:
        sessions[row["session"]] += 1
        if row["correction"] and corrected.get(row["session"]):
            repeated.add(row["session"])
        corrected[row["session"]] = row["correction"]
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
        "repeated_corrections": share(lambda s: s in repeated, (s for s, n in sessions.items() if n >= 3)),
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


def show_in(replies):
    """Tokens in. VS Code does not log them all, so a plus means that its part is missing."""
    known = [r for r in replies if r["source"] != "vscode-chat"]
    if not known:
        return "not known" if replies else "-"
    return short(tokens_in(known)) + ("+" if len(known) < len(replies) else "")


def show_usage(replies, prices):
    return (f"tokens {show_in(replies)} in, {short(tokens_out(replies))} out, "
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
           line("Tokens in, cache included", show_in),
           line("Tokens out", lambda p: short(tokens_out(p))),
           line("Estimated cost", lambda p: show_cost(p, prices)),
           line("Estimated cost per session", lambda p: show_cost(p, prices, per_session=True))]
    for key, title in (("source", "Tool"), ("model", "Model")):
        groups = grouped(periods[0], key)
        if groups:
            out += ["", f"| {title}, now | Tokens in | Tokens out | Estimated cost |", "|---|---|---|---|"]
            out += [f"| {name} | {show_in(rows)} | {short(tokens_out(rows))} | {show_cost(rows, prices)} |"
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


def agent_part(trial, pattern):
    """A warning when the agent did not have its instruction for the whole trial, as far as `apply` knows."""
    if not pattern.get("agent"):
        return ""
    if trial["applied"] is None:
        return " No `apply` is recorded for your agent's part, so this may show only what you did yourself."
    if trial["applied"] - trial["start"] > DAY:
        return (f" Your agent's part is recorded from {date(trial['applied'])}, "
                "so the first days may show only what you did yourself.")
    return ""


def compare_trial(db, trial, pattern, now):
    span = trial["days"] * DAY
    before = figures(db, trial["start"] - span, trial["start"])[1][pattern["metric"]]
    after = figures(db, trial["start"], min(now, trial["start"] + span))[1][pattern["metric"]]
    text = f"{METRICS[pattern['metric']]}: {show(before)} before, {show(after)} during."
    if min(before[1], after[1]) < ENOUGH:
        text += " Too few cases to say anything."
    return text + agent_part(trial, pattern)


def suggestions(db, days, now):
    """At most three patterns to try, as (name, pattern, value). One per metric, and none that was judged before."""
    current = figures(db, now - days * DAY, now)[1]
    judged = {r["pattern"] for r in db.execute("SELECT pattern FROM trials WHERE verdict IS NOT NULL")}
    hits = [(name, p, current[p["metric"]]) for name, p in load_patterns().items()
            if name not in judged and current[p["metric"]][1] >= ENOUGH and current[p["metric"]][0] > p["above"]]
    best = {}
    for hit in sorted(hits, key=lambda hit: hit[2][0] / hit[1]["above"], reverse=True):
        best.setdefault(hit[1]["metric"], hit)
    return list(best.values())[:3]


def habits_text(db, days, now):
    """The habits over a longer time, for all tools together and for each one."""
    start = now - days * DAY
    used = {r["source"] for r in db.execute("SELECT DISTINCT source FROM prompts WHERE at >= ? AND at < ?", (start, now))}
    tools = [tool for tool in TOOLS if tool in used]
    everything, split = figures(db, start, now)[1], {tool: figures(db, start, now, tool)[1] for tool in tools}
    out = ["", f"## Habits, the last {days} days", "",
           "| | " + " | ".join(["All", *(TOOLS[tool] for tool in tools)]) + " |", "|---|---" + "|---" * len(tools) + "|"]
    for key, label in METRICS.items():
        cells = [show(everything[key]), *(show(split[tool][key]) if key in PER_TOOL else "-" for tool in tools)]
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    return out


def feel_text(db, days, now):
    """How the work felt, by who did it. Empty without notes: the review does not need them."""
    rows = db.execute("SELECT who, SUM(feel = 'better') AS better, SUM(feel = 'same') AS same, SUM(feel = 'worse') AS worse "
                      "FROM notes WHERE at >= ? AND at < ? GROUP BY who", (now - days * DAY, now)).fetchall()
    if not rows:
        return []
    return ["", f"## How you felt afterwards, the last {days} days", "",
            "| Who did the work | Better | Same | Worse |", "|---|---|---|---|",
            *(f"| {r['who']} | {r['better']} | {r['same']} | {r['worse']} |" for r in rows)]


def review_text(db, days, now):
    patterns, habit_days = load_patterns(), max(days, HABIT_DAYS)
    counts, current = figures(db, now - days * DAY, now)
    earlier_counts, earlier = figures(db, now - 2 * days * DAY, now - days * DAY)
    out = [f"# Review, {date(now)}", "", f"The last {days} days, next to the {days} days before.", "",
           "| | Now | Before |", "|---|---|---|"]
    out += [f"| {name.capitalize()} | {counts[name]} | {earlier_counts[name]} |" for name in counts]
    out += [f"| {label} | {show(current[key])} | {show(earlier[key])} |" for key, label in METRICS.items()]
    out += habits_text(db, habit_days, now)
    out += feel_text(db, habit_days, now)
    out += usage_text(db, days, now)

    out += ["", "## Worth trying", "", f"Based on the last {habit_days} days.", ""]
    hits = suggestions(db, habit_days, now)
    for name, pattern, value in hits:
        out += [f"- **{pattern['title']}** (`{name}`). {METRICS[pattern['metric']]}: {show(value)}, "
                f"the line is {pattern['above']}%. {pattern['why']} {pattern['you']}"]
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

    def per_tool(rows):
        return [f"- {name}: {show_usage(group, prices)}" for name, group in sorted(grouped(rows, "source").items())]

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
        out += ["", *per_tool(total), "", "The cost is an estimate. "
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
            out += per_tool(replies[when])
            if len(sessions) > len(grouped(replies[when], "source")):
                out += ["", "Per session:", ""]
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


def stack(parts, scale):
    """Where each tool's part of a bar starts and how long it is, always in the same order."""
    start = 0
    for tool in TOOLS:
        if parts.get(tool):
            yield tool, start, parts[tool] * scale
            start += parts[tool] * scale


def columns(items, form, whole=True, axis_form=None, night=()):
    """Columns as SVG. Items are (label, {tool: value}, tip); only the highest one gets its value written out.
    The numbers in `night` get a shaded background."""
    left, right, top, bottom, high = 72, 12, 24, 28, 220
    values = [sum(parts.values()) for _, parts, _ in items]
    axis = ticks(max(values), whole)
    slot, plot = (760 - left - right) / len(items), high - top - bottom
    wide, floor, peak = min(24, slot - 2), high - bottom, values.index(max(values))
    out = [f'<svg viewBox="0 0 760 {high}">']
    out += [f'<rect class="night" x="{left + slot * n:.1f}" y="{top}" width="{slot:.1f}" height="{plot}"/>' for n in night]
    for tick in axis:
        y = floor - plot * tick / axis[-1]
        out.append(f'<line class="{"grid" if tick else "base"}" x1="{left}" x2="{760 - right}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{(axis_form or form)(tick)}</text>')
    every = math.ceil(len(items) / 8)
    for number, (label, parts, tip) in enumerate(items):
        centre = left + slot * (number + 0.5)
        shape = "".join(
            f'<rect class="column {tool}" x="{centre - wide / 2:.1f}" y="{floor - start - tall:.1f}" '
            f'width="{wide:.1f}" height="{tall:.1f}"/>' for tool, start, tall in stack(parts, plot / axis[-1]))
        out.append(mark(shape, (centre - slot / 2, top, slot, plot), tip))
        if values[number] and number == peak:
            y = floor - plot * values[number] / axis[-1] - 6
            out.append(f'<text class="value" x="{centre:.1f}" y="{y:.1f}" text-anchor="middle">{form(values[number])}</text>')
        if number % every == 0:
            out.append(f'<text x="{centre:.1f}" y="{high - 8}" text-anchor="middle">{escape(label)}</text>')
    return "".join(out) + "</svg>"


def bars(items, form):
    """Horizontal bars as SVG, each with its name and value. Items are as in `columns`."""
    left, row, room = 170, 34, 760 - 170 - 80
    values = [sum(parts.values()) for _, parts, _ in items]
    out = [f'<svg viewBox="0 0 760 {row * len(items)}">']
    for number, (label, parts, tip) in enumerate(items):
        y = row * number
        shape = f'<rect class="track" x="{left}" y="{y + 8}" width="{room}" height="18"/>' + "".join(
            f'<rect class="bar {tool}" x="{left + start:.1f}" y="{y + 8}" width="{wide:.1f}" height="18"/>'
            for tool, start, wide in stack(parts, room / (max(values) or 1)))
        out.append(f'<text x="{left - 10}" y="{y + 22}" text-anchor="end">{escape(label)}</text>'
                   + mark(shape, (left, y, 760 - left, row), tip)
                   + f'<text class="value" x="{left + room + 6}" y="{y + 22}">{form(values[number])}</text>')
    return "".join(out) + "</svg>"


def trend_lines(ends, series, limit, trial):
    """Percentages over time as SVG, one line per series. `series` maps a name to a value or None per point:
    None is a gap. `trial` is None or the (start, end) that gets a shaded background."""
    left, right, top, bottom, high = 56, 84, 26, 28, 220
    axis = ticks(max([limit, *(v for values in series.values() for v in values if v is not None)]), True)
    slot, plot, floor = (760 - left - right) / len(ends), high - top - bottom, high - bottom

    def across(at):
        return min(760 - right, max(left, 760 - right - slot * (0.5 + (ends[-1] - at) / (7 * DAY))))

    def up(value):
        return floor - plot * value / axis[-1]

    out = [f'<svg viewBox="0 0 760 {high}">']
    if trial:
        start, end = across(trial[0]), across(min(trial[1], ends[-1]))
        out.append(f'<rect class="trial" x="{start:.1f}" y="{top}" width="{max(2, end - start):.1f}" height="{plot}"/>'
                   f'<text x="{max(end, start + 2):.1f}" y="{top - 8}" text-anchor="end">trial</text>')
    for tick in axis:
        out.append(f'<line class="{"grid" if tick else "base"}" x1="{left}" x2="{760 - right}" y1="{up(tick):.1f}" y2="{up(tick):.1f}"/>'
                   f'<text x="{left - 8}" y="{up(tick) + 4:.1f}" text-anchor="end">{tick}%</text>')
    out.append(f'<line class="limit" x1="{left}" x2="{760 - right}" y1="{up(limit):.1f}" y2="{up(limit):.1f}"/>'
               f'<text x="{760 - right + 8}" y="{up(limit) + 4:.1f}">line {limit}%</text>')
    for name, values in reversed(series.items()):  # the first one ends up on top
        points = [None if v is None else (across(at), up(v)) for at, v in zip(ends, values)]
        for one, two in zip(points, points[1:]):
            if one and two:
                out.append(f'<line class="trend {name}" x1="{one[0]:.1f}" y1="{one[1]:.1f}" x2="{two[0]:.1f}" y2="{two[1]:.1f}"/>')
        out += [f'<circle class="dot {name}" cx="{p[0]:.1f}" cy="{p[1]:.1f}" r="5"/>' for p in points if p]
    every = math.ceil(len(ends) / 6)
    for number, at in enumerate(ends):
        day = datetime.fromtimestamp(at)
        tip = [f"{TREND_DAYS} days to {day:%d %b %Y}", ""] + [
            f"{TOOLS.get(name, 'All tools')}: {percent(values[number])}" for name, values in series.items()]
        out.append(mark("", (across(at) - slot / 2, top, slot, plot), "\n".join(tip)))
        if (len(ends) - 1 - number) % every == 0:
            out.append(f'<text x="{across(at):.1f}" y="{high - 8}" text-anchor="middle">{day:%d %b}</text>')
    return "".join(out) + "</svg>"


def percent(value):
    return "too few" if value is None else f"{value:.0f}%"


def html_table(head, rows):
    """A table. The first cell of a row can be a tool, which then gets its name and colour."""
    def cells(tag, values):
        first, *rest = values
        colour = f' class="key {first}"' if first in TOOLS else ""
        return (f"<tr><{tag}><span{colour}>{escape(TOOLS.get(first, str(first)))}</span></{tag}>"
                + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in rest) + "</tr>")

    return f'<div class="table"><table>{cells("th", head)}{"".join(cells("td", row) for row in rows)}</table></div>'


def section(title, note, svg, head, rows):
    return (f'<section><h2>{escape(title)}</h2><p>{escape(note)}</p><div class="plot">{svg}</div>'
            f"<details><summary>Show as a table</summary>{html_table(head, rows)}</details></section>")


def trend(db, metric, now):
    """The metric every week, for all tools together and for each one. None where there are too few cases."""
    ends = [now - 7 * DAY * n for n in reversed(range(TREND_WEEKS))]
    start = ends[0] - TREND_DAYS * DAY
    used = {r["source"] for r in db.execute("SELECT DISTINCT source FROM prompts WHERE at >= ? AND at < ?", (start, now))}
    tools = [tool for tool in TOOLS if tool in used] if metric in PER_TOOL else []
    series = {}
    for name, source in [("all", None), *((tool, tool) for tool in tools if len(tools) > 1)]:
        found = [figures(db, end - TREND_DAYS * DAY, end, source)[1][metric] for end in ends]
        series[name] = [value if cases >= ENOUGH else None for value, cases in found]
    known = [n for n in range(len(ends)) if any(values[n] is not None for values in series.values())]
    first = known[0] if known else len(ends)
    return ends[first:], {name: values[first:] for name, values in series.items()}


def habit_section(db, now):
    """The one habit to work on now: the open trial, or else the first suggestion."""
    patterns, trial = load_patterns(), open_trial(db)
    if trial and trial["pattern"] in patterns:
        name, end = trial["pattern"], trial["start"] + trial["days"] * DAY
        pattern = patterns[name]
        state = (f"Trial, day {int((now - trial['start']) // DAY) + 1} of {trial['days']}, until {date(end)}." if now < end
                 else "The trial is over. Decide with `verdict keep` or `verdict drop`.")
        numbers = compare_trial(db, trial, pattern, now)
    else:
        hits = [] if trial else suggestions(db, HABIT_DAYS, now)
        if not hits:
            return '<section class="wide"><h2>Your habit now</h2><p>Nothing stands out.</p></section>'
        name, pattern, value = hits[0]
        state = f"Suggested, not started yet. Start it with `try {name}`."
        numbers = f"{METRICS[pattern['metric']]}: {show(value)} in the last {HABIT_DAYS} days, the line is {pattern['above']}%."
    text = (f'<div><p>{escape(state.replace("`", ""))}</p><p class="do">{escape(pattern["you"])}</p>'
            f'<p>{escape(pattern["why"])}</p><p>{escape(numbers.replace("`", ""))}</p></div>')
    ends, series = trend(db, pattern["metric"], now)
    if len(ends) < 2:
        plot = "<div><p>Too few cases for a trend yet.</p></div>"
    else:
        names = {key: TOOLS.get(key, "All tools") for key in series}
        keys = "".join(f'<span class="key {key}">{label}</span>' for key, label in names.items())
        rows = [(f"{datetime.fromtimestamp(at):%d %b %Y}", *(percent(values[n]) for values in series.values()))
                for n, at in enumerate(ends)]
        svg = trend_lines(ends, series, pattern["above"], trial and (trial["start"], trial["start"] + trial["days"] * DAY))
        plot = (f'<div><p>{escape(METRICS[pattern["metric"]])}. Lower is better. Each point covers the {TREND_DAYS} days before it. '
                f'Above the dashed line, this habit is suggested.</p>'
                f'<p>{keys}</p><div class="plot">{svg}</div>'
                f'<details><summary>Show as a table</summary>{html_table([f"{TREND_DAYS} days to", *names.values()], rows)}</details></div>')
    return f'<section class="wide"><h2>Your habit now: {escape(pattern["title"])}</h2><div class="split">{text}{plot}</div></section>'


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
    asked, used, hours = defaultdict(list), defaultdict(list), defaultdict(list)

    def place(at):
        return count - 1 - (today.date() - datetime.fromtimestamp(at).date()).days // size

    for row in prompts:
        asked[place(row["at"])].append(row)
        hours[datetime.fromtimestamp(row["at"]).hour].append(row)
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

    def counts(rows):
        return {tool: len(group) for tool, group in grouped(rows, "source").items()}

    def costs(rows):
        return {tool: total(group) for tool, group in grouped(rows, "source").items()}

    def prompts_tip(rows, when):
        split = counts(rows)
        return "\n".join([plural(len(rows), "prompt"), when,
                          *([""] if split else []), *(f"{TOOLS[t]}: {split[t]}" for t in TOOLS if t in split)])

    def cost_tip(rows, when, key):
        lines = [f"{TOOLS.get(name, name)}: {show_cost(group, prices)}" for name, group in ranked(rows, key)]
        return [money(total(rows)), when, "", *lines] if rows else [money(0), when]

    spans = []
    for number in range(count):
        last = today - timedelta(days=size * (count - 1 - number))
        start = max(first, last - timedelta(days=size - 1))
        spans.append((f"{start:%d %b}", f"{start:%a %d %b %Y}" if size == 1 else f"{start:%d %b} to {last:%d %b %Y}"))

    out = [f'<h1 class="prompt">familiaris chart --days {days}</h1>'
           f"<p>{date(first.timestamp())} to {date(now)}, updated at {datetime.fromtimestamp(now):%H:%M}. Who is walking <em>whom</em>?</p>"
           "<p>" + "".join(f'<span class="key {tool}">{name}</span>' for tool, name in TOOLS.items()) + "</p><main>"]
    end = '</main><p class="prompt cursor"></p>'
    if not (prompts or replies):
        return "".join(out) + "<section><p>Nothing here yet.</p></section>" + end
    out.append(habit_section(db, now))

    def summary(name, asked, used):
        active = len({datetime.fromtimestamp(r["at"]).date() for r in asked})
        return (name, f"{len(asked):,}", f"{active} of {days}", show_in(used), short(tokens_out(used)) if used else "-",
                show_cost(used, prices))

    by_tool = [grouped(rows, "source") for rows in (prompts, replies)]
    out.append('<section class="wide total"><h2>Per tool</h2>' + html_table(
        ["Tool", "Prompts", "Active days", "Tokens in", "Tokens out", "Cost, estimate"],
        [*(summary(tool, by_tool[0].get(tool, []), by_tool[1].get(tool, [])) for tool in TOOLS),
         summary("Total", prompts, replies)]) + "</section>")

    names, per = list(TOOLS.values()), "per day" if size == 1 else f"per {size} days"
    if prompts:
        out.append(section(f"Prompts {per}", "What you asked, per tool.", columns(
            [(label, counts(asked[n]), prompts_tip(asked[n], span)) for n, (label, span) in enumerate(spans)], short),
            ["When", *names], [(span, *(counts(asked[n]).get(t, 0) for t in TOOLS)) for n, (_, span) in enumerate(spans)]))
        out.append(section("Prompts by hour", f"The shaded hours are the night, {LATE_FROM}:00 to {LATE_UNTIL:02}:00.", columns(
            [(f"{h:02}:00", counts(hours[h]), prompts_tip(hours[h], f"{h:02}:00 to {h:02}:59")) for h in range(24)], short,
            night=[h for h in range(24) if h >= LATE_FROM or h < LATE_UNTIL]),
            ["Hour", *names], [(f"{h:02}:00", *(counts(hours[h]).get(t, 0) for t in TOOLS)) for h in range(24)]))
    if any(cost(r, prices) for r in replies):
        out.append(section(f"Estimated cost {per}",
                           "Logged credits, or else API prices. On a subscription this is not what you pay.",
                           columns([(label, costs(used[n]), "\n".join(
                               cost_tip(used[n], span, "source") + (cost_tip(used[n], span, "model")[2:])))
                               for n, (label, span) in enumerate(spans)], money, whole=False, axis_form=round_money),
                           ["When", *names],
                           [(span, *(show_cost(grouped(used[n], "source").get(t, []), prices) for t in TOOLS))
                            for n, (_, span) in enumerate(spans)]))
        models = ranked(replies, "model")
        out.append(section("Estimated cost per model",
                           " ".join(cost_gaps(replies, prices)).replace("`", "") or "One bar per model, split by tool.",
                           bars([(name, costs(rows), "\n".join(cost_tip(rows, name, "source")))
                                 for name, rows in models if any(cost(r, prices) is not None for r in rows)], money),
                           ["Model", *names],
                           [(name, *(show_cost(grouped(rows, "source").get(t, []), prices) for t in TOOLS))
                            for name, rows in models]))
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


def start_trial(db, name, days, now):
    db.execute("INSERT INTO trials (pattern, start, days) VALUES (?,?,?)", (name, now, days))
    db.commit()


def cmd_try(db, args, now):
    patterns, trial = load_patterns(), open_trial(db)
    if args.pattern not in patterns:
        sys.exit(f"Unknown pattern. Choose from: {', '.join(patterns)}")
    if trial:
        sys.exit(f"`{trial['pattern']}` is still running. One change at a time, or you cannot tell what helped.")
    start_trial(db, args.pattern, args.days, now)
    save_chart(db, CHART_DAYS, now)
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
    save_chart(db, CHART_DAYS, now)
    print(f"`{trial['pattern']}`: {args.verdict}. Run `apply` to update your agent's instructions.")


def record_applied(db, now):
    """Remember when the open trial's instruction was first seen in a file. Only the time, not which file."""
    trial, patterns = open_trial(db), load_patterns()
    if (trial and trial["applied"] is None and now < trial["start"] + trial["days"] * DAY
            and patterns.get(trial["pattern"], {}).get("agent")):
        db.execute("UPDATE trials SET applied = ? WHERE id = ?", (now, trial["id"]))
        db.commit()
        save_chart(db, CHART_DAYS, now)


def cmd_apply(db, args, now):
    path = Path(args.to).expanduser().resolve()
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        new = with_block(old, active_instructions(db))
    except ValueError as error:
        sys.exit(f"{path}: {error}")
    if new == old:
        record_applied(db, now)
        print(f"{path} is up to date.")
        return
    print("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), str(path), str(path))))
    if not args.write:
        print("Nothing changed yet. Add --write to save this.")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    record_applied(db, now)
    print("Saved.")


def weekly_message(db, now):
    """What to do now, for the notification. It has to make sense without opening the review.
    Starts a trial of the first suggestion when none is open. The verdict and `apply` stay with the user."""
    patterns, trial, out = load_patterns(), open_trial(db), []
    if trial and trial["pattern"] in patterns:
        pattern = patterns[trial["pattern"]]
        if now >= trial["start"] + trial["days"] * DAY:
            out.append(f"{pattern['title']} is ready for `verdict`. {compare_trial(db, trial, pattern, now)}")
        else:
            out.append(f"Still trying: {pattern['title']}. {pattern['you']}")
    elif not trial:
        for name, pattern, _ in suggestions(db, HABIT_DAYS, now)[:1]:
            start_trial(db, name, TRIAL_DAYS, now)
            out.append(f"New trial until {date(now + TRIAL_DAYS * DAY)}: {pattern['title']}. {pattern['you']} "
                       "Not now? `verdict drop --early`.")
    if due_recalls(db, now):
        out.append("Something to `recall`.")
    return " ".join(out) or "Nothing stands out this week."


def apply_message(db, now):
    """While a trial runs without its instruction. Installing it stays with the user."""
    trial, patterns = open_trial(db), load_patterns()
    if (not trial or trial["applied"] is not None or now >= trial["start"] + trial["days"] * DAY
            or not patterns.get(trial["pattern"], {}).get("agent")):
        return ""
    return f"Your agent has a part in {patterns[trial['pattern']]['title']} too. Run `apply` to put it in its instructions."


def note_message(db, now):
    """Ask for a note after a day with AI, unless there is a recent one. Writing it stays with the user."""
    worked = db.execute("SELECT 1 FROM prompts WHERE at > ? AND at <= ?", (now - DAY, now)).fetchone()
    noted = db.execute("SELECT 1 FROM notes WHERE at > ?", (now - NOTE_AFTER * DAY,)).fetchone()
    if not worked or noted:
        return ""
    return "You worked with AI in the last day. What should you still know in a month? Run `note`."


def recall_message(db, now):
    """Only for a question that came due in the last day. The weekly message repeats the ones still waiting."""
    if any(note["at"] > now - (RECALL_AFTER + 1) * DAY for note in due_recalls(db, now)):
        return "A question from a month ago is ready. Run `recall`."
    return ""


def notify(message):
    print(message)
    if sys.platform == "darwin":  # the message is an argument, so its quotes cannot break the script
        subprocess.run(["osascript", "-e", "on run argv", "-e",
                        'display notification (item 1 of argv) with title "Familiaris"', "-e", "end run", message],
                       check=False)


def cmd_daily(db, args, now):
    collect(db)
    message, saved = "", sorted((home() / "reviews").glob("*.md"))
    if not saved or now - saved[-1].stat().st_mtime >= 7 * DAY:
        message = weekly_message(db, now)  # first, so that the review shows a trial that starts now
        save_review(review_text(db, 7, now), now)
    save_chart(db, CHART_DAYS, now)  # after the weekly part, so that the page shows the new trial
    # Apart from the weekly message, because macOS cuts off a long notification.
    for text in (message or recall_message(db, now), message and apply_message(db, now), note_message(db, now)):
        if text:
            notify(text)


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
    trying.add_argument("--days", type=positive, default=TRIAL_DAYS)
    verdict = add("verdict", cmd_verdict, "compare before and during, then keep or drop")
    verdict.add_argument("verdict", nargs="?", choices=["keep", "drop"])
    verdict.add_argument("--early", action="store_true")
    applying = add("apply", cmd_apply, "put tried and kept patterns in your agent's instructions")
    applying.add_argument("--to", default="~/.claude/CLAUDE.md")
    applying.add_argument("--write", action="store_true")
    add("recall", cmd_recall, "answer your own questions from a month ago")
    add("daily", cmd_daily, "collect, refresh the chart page, remind you of notes, and once a week review and start a trial (for the schedule)")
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
