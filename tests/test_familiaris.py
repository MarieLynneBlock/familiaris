"""All logs here are made up."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import familiaris as f  # noqa: E402

NOON = datetime(2026, 3, 10, 12, 0).timestamp()


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.dict(os.environ, {"HOME": folder.name, "FAMILIARIS_HOME": folder.name + "/data"})
        patch.start()
        self.addCleanup(patch.stop)
        diary = mock.patch.object(f, "DIARY", self.folder / "diary.md")
        diary.start()
        self.addCleanup(diary.stop)
        self.db = f.open_db()
        self.addCleanup(self.db.close)

    def write(self, name, rows):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(map(json.dumps, rows)) + '\n{"half a li', encoding="utf-8")
        return path

    def add(self, number, at, **values):
        row = {"id": str(number), "source": "test", "session": "s", "at": at, "words": 20,
               "opener": 0, "correction": 0, "stopped": 0} | values
        self.db.execute("INSERT INTO prompts VALUES (:id,:source,:session,:at,:words,:opener,:correction,:stopped)", row)

    def run_command(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            f.main(list(argv))
        return out.getvalue()


def claude(number, content, **extra):
    return {"type": "user", "uuid": f"u{number}", "sessionId": "s1", "entrypoint": "claude-vscode",
            "timestamp": f"2026-03-10T10:0{number}:00Z", "message": {"content": content}} | extra


def reply(number, model="claude-opus-5-6", at="2026-03-10T10:00:00Z", session="s1", **usage):
    return {"type": "assistant", "uuid": f"a{number}", "sessionId": session, "timestamp": at,
            "entrypoint": "claude-vscode", "message": {"id": f"m{number}", "model": model, "usage": usage,
                                                       "content": [{"type": "text", "text": "xyzzy"}]}}


class Usage(Case):
    def one(self, **values):
        return {"source": "claude-code", "model": "claude-opus-5-6", "fast": 0, "credits": None} | dict.fromkeys(f.TOKENS, 0) | values

    def test_a_reply_in_several_parts_counts_once(self):
        path = self.write("c.jsonl", [
            reply(1, input_tokens=5, output_tokens=1),
            reply(1, input_tokens=5, output_tokens=40, cache_read_input_tokens=7, cache_creation_input_tokens=30,
                  cache_creation={"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 20}),
            reply(2, model="<synthetic>", input_tokens=0, output_tokens=0),
            reply(3, input_tokens=9) | {"entrypoint": "sdk-cli"},
            claude(4, "build the owl"),
        ])
        [row] = f.read_claude_replies(path)
        self.assertEqual([row[key] for key in f.TOKENS], [5, 7, 10, 20, 40])
        path = self.write("t.jsonl", [reply(1, output_tokens=1) | {"cwd": "/private/tmp/eval-1"}])
        self.assertEqual(f.read_claude_replies(path), [])

    def test_only_claude_model_names_are_kept(self):
        for name, kept in (("claude-haiku-4-5-20251001", "claude-haiku-4-5"), ("claude-opus-4-20250514", "claude-opus-4"),
                           ("us.anthropic.claude-opus-5-5-v1:0", "claude-opus-5-5"),
                           ("arn:aws:bedrock:eu-west-1:123:secret-client", "other"), ("claude-opus-5.5", "claude-opus-5-5"),
                           ("copilot/gpt-6.1-terra", "gpt-6.1-terra"), ("gpt-5-secret", "gpt-5"), ("gpt-secret", "other"),
                           ("mai-code-2-flash-picker", "mai-code-2-flash"), ("copilot/auto", "auto")):
            [row] = f.read_claude_replies(self.write("c.jsonl", [reply(1, model=name, output_tokens=1)]))
            self.assertEqual(row["model"], kept)

    def test_subagents_and_branches_count_once_and_store_no_text(self):
        folder = ".claude/projects/secret-project/"
        self.write(folder + "s1.jsonl", [claude(1, "plugh"), reply(1, output_tokens=10)])
        self.write(folder + "s2.jsonl", [reply(1, output_tokens=10, session="s2")])
        for name in ("agent-1", "workflows/w1/agent-2"):
            self.write(f"{folder}s1/subagents/{name}.jsonl",
                       [claude(2, "side", isSidechain=True), reply(name[-1] + "0", output_tokens=5) | {"isSidechain": True}])
        for _ in range(2):
            f.collect(self.db)
        self.assertEqual(tuple(self.db.execute("SELECT COUNT(*), SUM(output) FROM replies").fetchone()), (3, 20))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM prompts").fetchone()[0], 1)
        dump = "\n".join(self.db.iterdump())
        for secret in ("xyzzy", "plugh", "secret-project"):
            self.assertNotIn(secret, dump)

    def test_cost(self):
        prices = f.load_prices()
        million = 1_000_000
        for values, dollars in (
                ({"input": million}, 4), ({"output": million}, 20), ({"cache_read": million}, 0.2),
                ({"cache_5m": million}, 5), ({"cache_1h": million}, 8), ({"output": million, "fast": 1}, 40),
                ({"model": "claude-haiku-5-5", "input": 100_000}, 0.01),
                ({"model": "claude-haiku-5-5", "input": 100_001}, 0.0500005)):
            self.assertAlmostEqual(f.cost(self.one(**values), prices), dollars, msg=values)
        self.assertIsNone(f.cost(self.one(model="other"), prices))
        self.assertEqual(f.show_cost([self.one(output=million), self.one(model="other")], prices), "$20.00+")
        for price in prices["models"].values():
            self.assertTrue({"input", "output", "cache_read"} <= price.keys())

    def shutdown(self, day, credits, **models):
        return {"type": "session.shutdown", "timestamp": f"2026-03-{day}T10:00:00Z", "data": {
            "totalNanoAiu": credits, "modelMetrics": {name.replace("_", "-"): {"usage": {
                "inputTokens": total, "cacheReadTokens": read, "cacheWriteTokens": 0, "outputTokens": out}}
                for name, (total, read, out) in models.items()}}}

    def test_copilot_cli_counts_a_resumed_session_once(self):
        path = self.write("s2/events.jsonl", [
            self.shutdown(10, 3e9, gpt_6_luna=(100, 60, 5)),
            self.shutdown(11, 5e9, gpt_6_luna=(150, 90, 9)),
            self.shutdown(11, 5e9, gpt_6_luna=(150, 90, 9)),
            self.shutdown(12, 1e9, gpt_6_luna=(10, 0, 1)),
            self.shutdown(12, None, gpt_6_luna=(10, 0, 1)),
            self.shutdown(13, 9e9, gpt_6_luna=(10, 0, 1), secretclient=(7, 0, 2))])
        rows = f.read_copilot_usage(path)
        self.assertEqual([(r["model"], r["input"], r["cache_read"], r["output"], r["credits"]) for r in rows],
                         [("gpt-6-luna", 40, 60, 5, 3), ("gpt-6-luna", 20, 30, 4, 2), ("gpt-6-luna", 10, 0, 1, 1),
                          ("other", 7, 0, 2, None)])
        self.assertEqual(len({r["id"] for r in rows}), 4)
        self.assertNotIn("secretclient", str(rows))
        start = {"type": "session.start", "data": {"context": {"cwd": "/tmp/eval"}}}
        self.assertEqual(f.read_copilot_usage(self.write("s3/events.jsonl", [start, self.shutdown(10, 1, a=(1, 0, 1))])), [])

    def test_vscode_usage_has_a_cost_only_when_logged(self):
        def request(number, **extra):
            return {"requestId": number, "timestamp": NOON * 1000, "modelId": "copilot/gpt-6-sol",
                    "message": {"text": "hoot"}} | extra
        path = self.write("v.jsonl", [
            {"kind": 0, "v": {"sessionId": "s3", "requests": [request("a"), request("b", completionTokens=8), request("c")]}},
            {"kind": 1, "k": ["requests", 0, "completionTokens"], "v": 5},
            {"kind": 1, "k": ["requests", 0, "promptTokens"], "v": 900},
            {"kind": 1, "k": ["requests", 0, "copilotCredits"], "v": 2.5}])
        rows, prices = f.read_vscode_usage(path), f.load_prices()
        self.assertEqual([(r["output"], r["input"], f.cost(r, prices)) for r in rows], [(5, 0, 0.025), (8, 0, None)])
        self.assertTrue(f.show_cost(rows, prices).endswith("+"))
        self.assertEqual(f.cost_gaps(rows, prices), ["Some VS Code chats have no logged cost."])

    def test_an_older_database_gets_the_new_column(self):
        self.db.execute("DROP TABLE replies")
        self.db.execute("CREATE TABLE replies (id TEXT PRIMARY KEY, source TEXT, session TEXT, at REAL, model TEXT, "
                        "fast INTEGER, input INTEGER, cache_read INTEGER, cache_5m INTEGER, cache_1h INTEGER, output INTEGER)")
        self.db.execute("INSERT INTO replies VALUES ('claude-code:m1', 'claude-code', 's1', 1, 'other', 0, 0, 0, 0, 0, 3)")
        self.db.commit()
        self.write(".claude/projects/p/s1.jsonl", [reply(1, output_tokens=9)])
        self.write(".copilot/session-state/s2/events.jsonl", [self.shutdown(10, 3e9, gpt_6_luna=(100, 60, 5))])
        with contextlib.closing(f.open_db()) as db:
            for _ in range(2):
                f.collect(db)
            self.assertEqual([tuple(r) for r in db.execute("SELECT source, output, credits FROM replies ORDER BY source")],
                             [("claude-code", 9, None), ("copilot-cli", 5, 3.0)])

    def test_review_and_diary_show_usage(self):
        self.assertNotIn("Tokens and cost", f.review_text(self.db, 7, NOON))
        for number, session, model in ((1, "a", "claude-opus-5-6"), (2, "b", "other")):
            row = self.one(id=str(number), source="claude-code", session=session, at=NOON + number, model=model,
                           output=1_000_000)
            self.db.execute("INSERT INTO replies VALUES (:id,:source,:session,:at,:model,:fast,"
                            ":input,:cache_read,:cache_5m,:cache_1h,:output,:credits)", row)
        self.add(1, NOON, session="a")
        review = f.review_text(self.db, 7, NOON + 100)
        self.assertIn("| Estimated cost | $20.00+ | - |", review)
        self.assertIn("| Estimated cost per session | $20.00+ | - |", review)
        self.assertIn("| other | 0 | 1.0M | not known |", review)
        self.assertIn("No price in `prices.toml`: other.", review)
        diary = f.diary_text(self.db, 14, NOON + 7200)
        self.assertIn("- claude-code: tokens 0 in, 2.0M out, estimate $20.00+ (claude-opus-5-6, other)", diary)
        self.assertIn("- claude-code, tokens from 12:00, 1 prompt: tokens 0 in, 1.0M out, estimate $20.00 (claude-opus-5-6)", diary)


class Readers(Case):
    def test_claude_keeps_only_human_prompts(self):
        path = self.write("c.jsonl", [
            claude(1, [{"type": "text", "text": "<ide_opened_file>x y z</ide_opened_file>"},
                       {"type": "text", "text": "build the owl"}]),
            claude(2, "done", origin={"kind": "task-notification"}),
            claude(3, "side", isSidechain=True),
            claude(4, [{"type": "tool_result", "content": "fine"}]),
            claude(5, "[Request interrupted by user]"),
            claude(6, "No, the other owl", origin={"kind": "human"}),
            claude(7, "scripted", entrypoint="sdk-cli"),
        ])
        prompts = f.read_claude(path)
        self.assertEqual([(p["words"], p["correction"], p["stopped"]) for p in prompts], [(3, 0, 1), (4, 1, 0)])

    def test_copilot(self):
        def row(number, kind, **data):
            return {"type": kind, "id": str(number), "timestamp": "2026-03-10T10:00:00Z", "data": data}
        path = self.write("s2/events.jsonl", [
            row(1, "user.message", content="feed the owl"),
            row(2, "permission.completed", result={"kind": "denied-interactively-by-user"}),
            row(3, "user.message", content="go on", source="autopilot", isAutopilotContinuation=True),
        ])
        prompts = f.read_copilot(path)
        self.assertEqual([(p["session"], p["words"], p["stopped"]) for p in prompts], [("s2", 3, 1)])

    def test_scripted_runs_are_left_out(self):
        path = self.write("c.jsonl", [claude(1, "run the test", cwd="/private/tmp/eval-1"),
                                      claude(2, "typed by hand", cwd="/Users/someone/tmp/owl")])
        self.assertEqual(len(f.read_claude(path)), 1)
        path = self.write("s4/events.jsonl", [
            {"type": "session.start", "data": {"context": {"cwd": "/var/folders/x/eval-2"}}},
            {"type": "user.message", "id": "1", "timestamp": "2026-03-10T10:00:00Z", "data": {"content": "run"}}])
        self.assertEqual(f.read_copilot(path), [])

    def test_vscode_replays_changes(self):
        def request(number):
            return {"requestId": number, "timestamp": NOON * 1000, "message": {"text": "one two"}}
        path = self.write("v.jsonl", [
            {"kind": 0, "v": {"sessionId": "s3", "requests": [request("a")]}},
            {"kind": 2, "k": ["requests"], "v": [request("b")]},
            {"kind": 1, "k": ["requests", 1, "modelState"], "v": {"value": 2}},
        ])
        self.assertEqual([p["stopped"] for p in f.read_vscode(path)], [0, 1])

    def test_no_text_is_stored_and_collecting_twice_adds_nothing(self):
        self.write(".claude/projects/secret-project/s1.jsonl", [claude(1, "xyzzy plugh")])
        for _ in range(2):
            f.collect(self.db)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM prompts").fetchone()[0], 1)
        dump = "\n".join(self.db.iterdump())
        for secret in ("xyzzy", "plugh", "secret-project"):
            self.assertNotIn(secret, dump)

    def test_corrections(self):
        for text in ("no, undo that", "Nee, niet zo", "Non, pas ça", "that's not it"):
            self.assertTrue(f.CORRECTION.match(text), text)
        for text in ("no problem, go on", "now add a test", "note the date", "notes please"):
            self.assertFalse(f.CORRECTION.match(text), text)


class Loop(Case):
    def test_figures(self):
        for number in range(6):  # 12:00 to 14:05 with no real break
            self.add(number, NOON + number * 25 * 60, opener=number == 0, words=3)
        self.add(9, NOON + 11 * 3600, session="t")
        counts, metrics = f.figures(self.db, NOON, NOON + f.DAY)
        self.assertEqual(counts, {"prompts": 7, "sessions": 2, "active days": 1})
        self.assertEqual(metrics["thin_openers"], (100, 1))
        self.assertEqual(metrics["long_stretches"], (100, 1))
        self.assertAlmostEqual(metrics["late"][0], 100 / 7)

    def test_review_suggests_only_with_enough_cases(self):
        for number in range(f.ENOUGH - 1):
            self.add(number, NOON + number, correction=1)
        self.assertNotIn("restate-first", f.review_text(self.db, 7, NOON + 100))
        self.add(99, NOON + 50, correction=1)
        self.assertIn("restate-first", f.review_text(self.db, 7, NOON + 100))

    def test_repeated_corrections_are_two_in_a_row_in_one_session(self):
        for session, marks in {"a": (0, 1, 1), "b": (1, 0, 1), "c": (0, 1, 0), "d": (1, 1)}.items():
            for number, mark in enumerate(marks):  # the sessions run at the same time
                self.add(f"{session}{number}", NOON + number, session=session, correction=mark, source="copilot-cli")
        metrics = f.figures(self.db, NOON, NOON + 100)[1]
        self.assertEqual(metrics["repeated_corrections"], (100 / 3, 3))
        self.assertEqual(f.figures(self.db, NOON, NOON + 100, "claude-code")[1]["repeated_corrections"], (0, 0))

    def long_days(self, days):
        for day in range(days):
            for number in range(8):  # 2 hours and 20 minutes without a break
                self.add(f"{day}-{number}", NOON - day * f.DAY + number * 1200, session=str(day), source="claude-code")

    def test_suggestions_look_back_further_than_the_review(self):
        self.long_days(12)
        text = f.review_text(self.db, 7, NOON + 4 * 3600)
        self.assertIn("`off-the-lead`", text)
        self.assertIn("| | All | Claude Code |", text)
        self.assertIn("without a break | 100% of 12 | - |", text)
        self.assertNotIn("How you felt", text)

    def test_one_suggestion_per_metric_and_none_that_was_judged(self):
        for number in range(f.ENOUGH):
            self.add(number, NOON + number, correction=1)
        def names():
            return [name for name, _, _ in f.suggestions(self.db, 28, NOON + 100)]
        self.assertEqual(names(), ["restate-first"])
        self.db.execute("INSERT INTO trials (pattern, start, days, verdict) VALUES ('restate-first', ?, 14, 'drop')", (NOON,))
        self.assertEqual(names(), ["rough-version-first"])

    def test_review_shows_how_it_felt(self):
        for feel in ("worse", "worse", "better"):
            self.db.execute("INSERT INTO notes (at, task, who, feel, question) VALUES (?, 'owls', 'agent', ?, '')", (NOON, feel))
        self.assertIn("| agent | 1 | 0 | 2 |", f.review_text(self.db, 7, NOON + 100))

    def test_weekly_message_works_without_notes_or_the_review(self):
        now = NOON + 4 * 3600
        self.assertEqual(f.weekly_message(self.db, now), "Nothing stands out this week.")
        self.long_days(12)
        self.assertIn("New trial until 24 Mar 2026: Off the lead.", f.weekly_message(self.db, now))
        self.assertEqual(f.open_trial(self.db)["pattern"], "off-the-lead")
        self.assertIn("Still trying: Off the lead.", f.weekly_message(self.db, now))
        self.db.execute("UPDATE trials SET start = ?", (now - 14 * f.DAY,))
        self.assertIn("ready for `verdict`", f.weekly_message(self.db, now))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM trials").fetchone()[0], 1)  # it waits for the verdict
        self.db.execute("UPDATE trials SET verdict = 'drop'")
        self.assertEqual(f.weekly_message(self.db, now), "Nothing stands out this week.")

    def test_daily_starts_a_trial_and_leaves_the_instructions_alone(self):
        now = datetime.now().timestamp()
        for number in range(f.ENOUGH):
            self.add(number, now - 60 - number, correction=1)
        self.db.commit()
        with mock.patch.object(f.subprocess, "run"):
            text = self.run_command("daily")
        self.assertIn("New trial until", text)
        self.assertIn("Run `apply`", text)
        self.assertEqual(f.open_trial(self.db)["pattern"], "restate-first")
        self.assertIn("Trial, day 1 of 14", (self.folder / "data/chart.html").read_text(encoding="utf-8"))
        [review] = (self.folder / "data/reviews").glob("*.md")
        self.assertIn("Trial `restate-first` runs until", review.read_text(encoding="utf-8"))
        self.assertFalse((self.folder / ".claude/CLAUDE.md").exists())

    def test_note_message_needs_work_and_no_recent_note(self):
        self.assertEqual(f.note_message(self.db, NOON), "")
        self.add(1, NOON - f.DAY - 60)
        self.assertEqual(f.note_message(self.db, NOON), "")  # that was not in the last day
        self.add(2, NOON - 60)
        self.assertIn("Run `note`", f.note_message(self.db, NOON))
        self.db.execute("INSERT INTO notes (at, question) VALUES (?, '')", (NOON - 2 * f.DAY - 120,))
        self.assertEqual(f.note_message(self.db, NOON), "")
        self.assertIn("Run `note`", f.note_message(self.db, NOON + f.DAY - 90))

    def test_recall_message_comes_once(self):
        self.db.execute("INSERT INTO notes (at, question) VALUES (?, 'Why owls?')", (NOON,))
        due = NOON + f.RECALL_AFTER * f.DAY
        self.assertEqual(f.recall_message(self.db, due - 60), "")
        self.assertIn("Run `recall`", f.recall_message(self.db, due + 60))
        self.assertNotIn("owls", f.recall_message(self.db, due + 60))
        self.assertEqual(f.recall_message(self.db, due + f.DAY + 60), "")

    def test_daily_sends_the_reminders_apart_from_the_weekly_message(self):
        now = datetime.now().timestamp()
        self.add(1, now - 60)
        self.db.execute("INSERT INTO notes (at, question) VALUES (?, 'Why owls?')", (now - f.RECALL_AFTER * f.DAY - 60,))
        self.db.commit()
        with mock.patch.object(f, "notify") as notify:
            self.run_command("daily")
            weekly = [call.args[0] for call in notify.call_args_list]
            notify.reset_mock()
            self.run_command("daily")
            daily = [call.args[0] for call in notify.call_args_list]
        self.assertEqual(len(weekly), 2)
        self.assertIn("Something to `recall`.", weekly[0])
        self.assertIn("Run `note`", weekly[1])
        self.assertEqual(len(daily), 2)
        self.assertIn("Run `recall`", daily[0])
        self.assertIn("Run `note`", daily[1])

    def test_trial_from_start_to_dropped(self):
        target = self.folder / "CLAUDE.md"
        target.write_text("# Mine\n", encoding="utf-8")
        self.run_command("try", "brief-first")
        with self.assertRaises(SystemExit):
            self.run_command("try", "restate-first")
        self.run_command("apply", "--to", str(target))
        self.assertEqual(target.read_text(), "# Mine\n")
        self.run_command("apply", "--to", str(target), "--write")
        self.assertIn("what done looks like", target.read_text())
        with self.assertRaises(SystemExit):
            self.run_command("verdict", "drop")
        self.run_command("verdict", "drop", "--early")
        self.run_command("apply", "--to", str(target), "--write")
        self.assertEqual(target.read_text(), "# Mine\n")

    def test_a_trial_knows_when_its_instruction_was_applied(self):
        target = self.folder / "CLAUDE.md"
        pattern = f.load_patterns()["brief-first"]
        applied = lambda: f.open_trial(self.db)["applied"]  # noqa: E731
        result = lambda: f.compare_trial(self.db, f.open_trial(self.db), pattern, datetime.now().timestamp())  # noqa: E731
        self.run_command("try", "brief-first")
        self.run_command("apply", "--to", str(target))
        self.assertIsNone(applied())  # it was only shown
        self.assertIn("No `apply` is recorded", result())
        self.run_command("apply", "--to", str(target), "--write")
        first = applied()
        self.assertIsNotNone(first)
        self.assertNotIn("your", result().lower())
        self.run_command("apply", "--to", str(target))
        self.assertEqual(applied(), first)
        self.db.execute("UPDATE trials SET applied = NULL")
        self.db.commit()
        self.run_command("apply", "--to", str(target))  # already in the file
        self.assertIsNotNone(applied())
        self.db.execute("UPDATE trials SET start = start - ?", (3 * f.DAY,))
        self.db.commit()
        self.assertIn("is recorded from", result())
        self.db.execute("UPDATE trials SET applied = NULL, start = start - ?", (14 * f.DAY,))
        self.db.commit()
        self.run_command("apply", "--to", str(target))
        self.assertIsNone(applied())  # after the trial it is too late to count

    def test_apply_message_only_while_the_agent_misses_its_part(self):
        self.assertEqual(f.apply_message(self.db, NOON), "")
        f.start_trial(self.db, "off-the-lead", 14, NOON)  # this one has no part for the agent
        self.assertEqual(f.apply_message(self.db, NOON), "")
        self.assertNotIn("apply", f.compare_trial(self.db, f.open_trial(self.db), f.load_patterns()["off-the-lead"], NOON))
        self.db.execute("UPDATE trials SET pattern = 'brief-first'")
        self.assertIn("Run `apply`", f.apply_message(self.db, NOON))
        self.assertEqual(f.apply_message(self.db, NOON + 14 * f.DAY), "")
        self.db.execute("UPDATE trials SET applied = ?", (NOON,))
        self.assertEqual(f.apply_message(self.db, NOON), "")

    def test_an_older_database_keeps_its_trials(self):
        self.db.execute("DROP TABLE trials")
        self.db.execute("CREATE TABLE trials (id INTEGER PRIMARY KEY, pattern TEXT, start REAL, days INTEGER, verdict TEXT, ended REAL)")
        self.db.execute("INSERT INTO trials (pattern, start, days) VALUES ('brief-first', ?, 14)", (NOON,))
        self.db.commit()
        with contextlib.closing(f.open_db()) as db:
            self.assertEqual(f.open_trial(db)["pattern"], "brief-first")
            self.assertIn("Run `apply`", f.apply_message(db, NOON))

    def test_apply_keeps_the_rest_and_refuses_damaged_markers(self):
        text = f.with_block("before\n", ["one"]) + "after\n"
        changed = f.with_block(text, ["two"])
        self.assertTrue(changed.startswith("before\n") and changed.endswith("after\n"))
        self.assertNotIn("- one", changed)
        for damaged in (f.BEGIN, f.END, f.END + f.BEGIN):
            with self.assertRaises(ValueError):
                f.with_block(damaged, ["x"])

    def test_note_and_recall_after_a_month(self):
        with mock.patch("builtins.input", side_effect=["owls", "agent", "same", "Why owls?", "They hoot."]):
            self.run_command("note")
        self.assertIn("Nothing to recall", self.run_command("recall"))
        self.db.execute("UPDATE notes SET at = at - ?", (31 * f.DAY,))
        self.db.commit()
        with mock.patch("builtins.input", side_effect=["No idea", "no"]):
            self.assertIn("They hoot.", self.run_command("recall"))
        self.assertIn("| agent | 0 of 1 |", f.review_text(self.db, 7, datetime.now().timestamp()))

    def test_diary_shows_days_newest_first_and_hides_answers(self):
        self.add(1, NOON - f.DAY, source="claude-code")
        self.add(2, NOON, source="vscode-chat")
        self.add(3, NOON + 3600, source="vscode-chat")
        self.add(4, NOON - 20 * f.DAY)
        self.db.execute("INSERT INTO notes (at, task, who, feel, question, answer) VALUES (?,?,?,?,?,?)",
                        (NOON, "owls", "together", "better", "Why owls?", "They hoot."))
        self.db.execute("INSERT INTO trials (pattern, start, days) VALUES ('brief-first', ?, 14)",
                        (NOON - 2 * f.DAY,))
        text = f.diary_text(self.db, 14, NOON + 7200)
        self.assertIn("AI used on 2 of 14 days. Prompts per tool: "
                      "claude-code 1, copilot-cli 0, vscode-chat 2.", text)
        self.assertIn("2 prompts in 1 session, 12:00 to 13:00 (vscode-chat)", text)
        self.assertIn("- owls (by: together, felt: better)", text)
        self.assertIn("No AI use collected.\n\n- Started trial `brief-first`", text)
        self.assertLess(text.index("10 Mar"), text.index("09 Mar"))
        self.assertNotIn("They hoot.", text)

    def test_diary_without_anything(self):
        self.assertIn("Nothing here yet.", self.run_command("diary"))
        self.assertIn("Nothing here yet.", f.DIARY.read_text(encoding="utf-8"))
        self.assertEqual(f.DIARY.stat().st_mode & 0o777, 0o600)

    def test_chart_shows_figures_and_no_notes(self):
        self.assertIn("Nothing here yet.", f.chart_html(self.db, 30, NOON))
        for number, days in enumerate((0, 29, 31), 1):
            self.add(number, NOON - days * f.DAY, source="claude-code")
        self.db.execute("INSERT INTO notes (at, task, who, feel) VALUES (?, 'owls', 'me', 'same')", (NOON,))
        for number, model in enumerate(("claude-opus-5-6", "other")):
            self.db.execute("INSERT INTO replies VALUES (?, 'claude-code', 's', ?, ?, 0, 0, 0, 0, 0, 1000000, NULL)",
                            (number, NOON, model))
        page = f.chart_html(self.db, 30, NOON + 60)
        for text in ("<td>2</td><td>2 of 30</td>", "$20.00+", "No price in prices.toml: other.", "1 prompt\nTue 10 Mar 2026"):
            self.assertIn(text, page)
        self.assertNotIn("owls", page)
        self.assertEqual(page.count('<rect class="night"'), 8)
        self.assertNotIn("copilot-cli\" x=", page)
        self.add(4, NOON, source="copilot-cli")
        page = f.chart_html(self.db, 30, NOON + 60)
        self.assertIn('class="column copilot-cli"', page)
        self.assertIn("2 prompts\nTue 10 Mar 2026\n\nClaude Code: 1\nCopilot CLI: 1", page)
        for days in (1, 62, 63, 365, 2000):  # every period has to fit
            self.assertIn("<svg", f.chart_html(self.db, days, NOON + 60))

    def test_chart_starts_with_the_habit(self):
        now = NOON + 4 * 3600
        self.add(0, NOON, source="claude-code")
        self.assertIn("Nothing stands out.", f.chart_html(self.db, 30, now))
        self.db.execute("DELETE FROM prompts")
        self.long_days(40)
        page = f.chart_html(self.db, 30, now)
        self.assertIn("Start it with try off-the-lead.", page)
        self.assertIn("All tools: 100%", page)
        self.assertNotIn('class="trial"', page)
        self.assertLess(page.index("Your habit now"), page.index("Per tool"))
        f.start_trial(self.db, "off-the-lead", 14, now - 2 * f.DAY)
        page = f.chart_html(self.db, 30, now)
        self.assertIn("Trial, day 3 of 14, until 22 Mar 2026.", page)
        self.assertIn('class="trial"', page)
        self.db.execute("UPDATE trials SET start = ?", (now - 14 * f.DAY,))
        self.assertIn("The trial is over.", f.chart_html(self.db, 30, now))

    def test_trend_has_gaps_and_splits_by_tool(self):
        for tool, days in (("claude-code", (0, 21)), ("copilot-cli", (0,))):
            for day in days:
                for number in range(f.ENOUGH):
                    self.add(f"{tool}{day}-{number}", NOON - day * f.DAY - number, source=tool, correction=number % 2)
        ends, series = f.trend(self.db, "corrections", NOON + 1)
        self.assertEqual(series, {"all": [50, 50, None, 50], "claude-code": [50, 50, None, 50],
                                  "copilot-cli": [None, None, None, 50]})
        self.assertEqual(len(ends), 4)
        self.assertEqual(list(f.trend(self.db, "long_stretches", NOON + 1)[1]), ["all"])

    def test_chart_axis(self):
        self.assertEqual(f.ticks(7, True), [0, 2, 4, 6, 8])
        self.assertEqual(f.ticks(0, True), [0, 1])
        self.assertGreaterEqual(f.ticks(0.37, False)[-1], 0.37)

    def test_chart_is_private_and_opens(self):
        with mock.patch.object(f.webbrowser, "open") as opened:
            self.run_command("chart", "--no-open")
            opened.assert_not_called()
            self.run_command("chart")
            opened.assert_called_once()
        path = self.folder / "data/chart.html"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("http", path.read_text(encoding="utf-8"))

    def test_daily_refreshes_the_chart_without_opening_it(self):
        with mock.patch.object(f.webbrowser, "open") as opened, mock.patch.object(f.subprocess, "run"):
            self.assertIn("Nothing stands out", self.run_command("daily"))
            self.assertEqual(self.run_command("daily"), "")  # the message comes once a week
        opened.assert_not_called()
        self.assertIn("updated at", (self.folder / "data/chart.html").read_text(encoding="utf-8"))

    def test_git_ignores_the_diary(self):
        subprocess.run(["git", "check-ignore", "-q", "diary.md"], cwd=ROOT, check=True)

    def test_patterns_are_valid(self):
        self.assertTrue(f.load_patterns())


class PrePush(unittest.TestCase):
    def push(self, message, author="Someone <someone@example.com>"):
        with tempfile.TemporaryDirectory() as folder:
            def git(*args, **kwargs):
                return subprocess.run(["git", "-c", "user.name=Someone", "-c", "user.email=someone@example.com",
                                       "-c", f"core.hooksPath={ROOT / '.githooks'}", "-c", "commit.gpgsign=false", *args],
                                      cwd=folder, capture_output=True, text=True, **kwargs)
            git("init", "-q", "-b", "main", check=True)
            git("init", "-q", "--bare", "remote.git", check=True)
            git("commit", "--allow-empty", "-m", message, "--author", author, check=True)
            return git("push", "./remote.git", "main").returncode

    def test_attribution_is_stopped(self):
        self.assertNotEqual(self.push("a\n\nCo-Authored-By: Claude <noreply@anthropic.com>"), 0)
        self.assertNotEqual(self.push("a\n\n🤖 Generated with [Claude Code](https://claude.com)"), 0)
        self.assertNotEqual(self.push("a", "Copilot <copilot@example.com>"), 0)

    def test_mentioning_a_tool_is_allowed(self):
        self.assertEqual(self.push("feature(collect): read Copilot and Claude logs"), 0)


if __name__ == "__main__":
    unittest.main()
