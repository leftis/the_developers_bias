"""Tests for transcripts.py and token_report.py, run on synthetic fixtures.

Fixtures in scripts/fixtures/ hold invented text, ids and model names, no real transcript data:
  calls.jsonl    api_calls cases: repeated id, cache writes, <synthetic>, bad lines
  session.jsonl  turns, plan steps and tool results; session/subagents/ has two subagent runs

Run: python3 -m unittest discover scripts
"""
import collections
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import token_report
import transcripts

SCRIPTS = pathlib.Path(__file__).resolve().parent
CALLS = SCRIPTS / "fixtures" / "calls.jsonl"
SESSION = SCRIPTS / "fixtures" / "session.jsonl"
REPORT = SCRIPTS / "token_report.py"


def write(directory, name, *lines):
    """Writes a small file for one test and returns its path."""
    path = pathlib.Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line + "\n" for line in lines))
    return path


def reply(mid, *blocks):
    """An assistant entry: one API call with the given content blocks."""
    usage = {"input_tokens": 1, "output_tokens": 1}
    return {"type": "assistant", "message": {"id": mid, "model": "m", "content": list(blocks), "usage": usage}}


def plan_call(tool_use_id, **args):
    """A tool_use block that calls update_plan with `args`."""
    return {"type": "tool_use", "id": tool_use_id, "name": "mcp__ccd_turn__update_plan", "input": args}


class ReadEntriesTest(unittest.TestCase):
    def test_skips_invalid_blank_and_non_object_lines(self):
        entries = transcripts.read_entries(CALLS)
        self.assertEqual(len(entries), 9)  # 13 lines: "not json", a blank, "[1, 2, 3]", a cut last line are skipped
        self.assertTrue(all(isinstance(e, dict) for e in entries))

    def test_keeps_file_order(self):
        types = [e["type"] for e in transcripts.read_entries(CALLS)]
        self.assertEqual(types[:3], ["custom-title", "user", "assistant"])

    def test_last_line_cut_inside_a_multi_byte_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "cut.jsonl"
            path.write_bytes(b'{"type": "user"}\n{"text": "\xe2\x82')
            self.assertEqual(transcripts.read_entries(path), [{"type": "user"}])


class ApiCallsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls = transcripts.api_calls(transcripts.read_entries(CALLS))
        cls.by_id = {c["id"]: c for c in cls.calls}

    def test_one_call_per_message_id_in_file_order(self):
        self.assertEqual([c["id"] for c in self.calls], ["msg_repeat", "msg_cache_mix", "msg_old_format"])
        self.assertEqual([c["model"] for c in self.calls], ["model-big", "model-big", "model-small"])

    def test_call_has_the_fields_the_cost_hook_reads(self):
        call = self.by_id["msg_repeat"]
        self.assertEqual(set(call), {"id", "model", "fresh", "write_1h", "write_5m", "read", "out", "thinking",
                                     "context", "units"})
        self.assertEqual((call["fresh"], call["read"]), (5, 1000))

    def test_repeated_id_keeps_the_usage_with_the_largest_output(self):
        # lines of msg_repeat: output 8, 120 (thinking 70), 90 (thinking 40, later in the file)
        call = self.by_id["msg_repeat"]
        self.assertEqual((call["out"], call["thinking"]), (120, 70))

    def test_1h_and_5m_cache_writes_stay_apart(self):
        call = self.by_id["msg_cache_mix"]
        self.assertEqual((call["write_1h"], call["write_5m"]), (300, 40))

    def test_without_cache_creation_object_the_total_counts_as_5m_write(self):
        call = self.by_id["msg_old_format"]
        self.assertEqual((call["write_1h"], call["write_5m"]), (0, 80))

    def test_synthetic_message_is_skipped(self):
        self.assertNotIn("msg_synth", self.by_id)

    def test_message_without_id_is_skipped(self):
        self.assertNotIn(None, self.by_id)
        self.assertEqual(len(self.calls), 3)

    def test_context_and_units(self):
        expected = {"msg_repeat": (1105, 905.0), "msg_cache_mix": (2342, 1102.0), "msg_old_format": (481, 191.0)}
        for mid, (context, units) in expected.items():
            self.assertEqual(self.by_id[mid]["context"], context, mid)
            self.assertAlmostEqual(self.by_id[mid]["units"], units, msg=mid)


class SubagentsTest(unittest.TestCase):
    def test_meta_file_gives_description_and_agent_type(self):
        first = transcripts.subagents(SESSION)[0]
        self.assertEqual((first["description"], first["agent_type"]), ("Review the diff", "general-purpose"))
        self.assertEqual([c["id"] for c in first["calls"]], ["msg_s1", "msg_s2"])

    def test_without_meta_file_description_is_the_file_name_and_type_a_question_mark(self):
        second = transcripts.subagents(SESSION)[1]
        self.assertEqual((second["description"], second["agent_type"]), ("agent-two", "?"))
        self.assertEqual([c["id"] for c in second["calls"]], ["msg_t1"])

    def test_only_jsonl_files_are_runs(self):
        # the folder also holds agent-one.meta.json and agent-one.prefix.json
        self.assertEqual(len(transcripts.subagents(SESSION)), 2)

    def test_no_folder_gives_empty_list(self):
        self.assertEqual(transcripts.subagents(CALLS), [])

    def test_unreadable_meta_file_is_like_no_meta_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = write(tmp, "s.jsonl")
            write(tmp, "s/subagents/agent-x.jsonl")
            write(tmp, "s/subagents/agent-x.meta.json", "{not json")
            run = transcripts.subagents(session)[0]
        self.assertEqual((run["description"], run["agent_type"], run["calls"]), ("agent-x", "?", []))


class GroupByStepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = transcripts.read_entries(SESSION)
        cls.groups = token_report.group_by_step(cls.entries)
        cls.where = {c["id"]: (g["turn"], g["step"]) for g in cls.groups for c in g["calls"]}

    def test_group_fields(self):
        self.assertEqual(set(self.groups[0]), {"turn", "step", "calls", "tools"})
        self.assertIsInstance(self.groups[0]["tools"], collections.Counter)

    def test_one_group_per_turn_and_step_in_order_of_first_call(self):
        self.assertEqual([(g["turn"], g["step"]) for g in self.groups], [
            (1, "(before plan)"), (1, "1. Alpha"), (1, "2. Beta"), (1, "3. Gamma"),
            (2, "3. Gamma"), (2, "2. Echo"), (3, "2. Echo")])
        self.assertEqual(sum(len(g["calls"]) for g in self.groups), 10)

    def test_calls_before_any_plan(self):
        self.assertEqual(self.where["msg_m1"], (1, "(before plan)"))

    def test_step_after_items_is_the_one_in_progress(self):
        self.assertEqual(self.where["msg_m3"], (1, "1. Alpha"))

    def test_step_after_advance(self):
        self.assertEqual(self.where["msg_m5"], (1, "2. Beta"))

    def test_step_after_start_counts_from_1(self):
        self.assertEqual(self.where["msg_m7"], (1, "3. Gamma"))

    def test_new_items_replace_the_plan(self):
        self.assertEqual(self.where["msg_m9"], (2, "2. Echo"))  # items: Delta completed, Echo in progress

    def test_a_plan_update_changes_only_later_calls(self):
        # msg_m2 sets the plan, msg_m4 advances it, msg_m6 starts step 3: each is charged to the step before
        self.assertEqual(self.where["msg_m2"], (1, "(before plan)"))
        self.assertEqual(self.where["msg_m4"], (1, "1. Alpha"))
        self.assertEqual(self.where["msg_m6"], (1, "2. Beta"))

    def test_the_plan_stays_when_a_new_turn_starts(self):
        self.assertEqual(self.where["msg_m8"], (2, "3. Gamma"))

    def test_split_user_message_is_one_turn(self):
        self.assertEqual((self.where["msg_m8"][0], self.where["msg_m9"][0]), (2, 2))

    def test_tool_result_with_a_text_block_is_not_a_turn(self):
        self.assertEqual(self.where["msg_m5"][0], 1)

    def test_synthetic_message_does_not_start_a_turn(self):
        self.assertEqual(self.where["msg_m10"][0], 3)

    def test_tools_are_counted_by_short_name_with_the_call_that_used_them(self):
        self.assertEqual([dict(g["tools"]) for g in self.groups], [
            {"Read": 1, "update_plan": 1, "Bash": 1},  # Bash comes after update_plan in msg_m2: same call, same step
            {"Edit": 1, "update_plan": 1, "Bash": 1},
            {"Read": 1, "update_plan": 1},
            {},
            {"update_plan": 1},
            {},
            {}])


class NoStepInProgressTest(unittest.TestCase):
    """A plan exists but no step is in progress: the step is `(no step in progress)`, not `(before plan)`."""

    def steps(self, *entries):
        groups = token_report.group_by_step(list(entries))
        return {call["id"]: group["step"] for group in groups for call in group["calls"]}

    def test_after_advance_past_the_last_step(self):
        steps = self.steps(
            reply("m1", plan_call("t1", items=[{"content": "A", "status": "in_progress"}])),
            reply("m2", plan_call("t2", advance=True)),
            reply("m3"))
        self.assertEqual(steps, {"m1": "(before plan)", "m2": "1. A", "m3": "(no step in progress)"})

    def test_after_items_without_a_step_in_progress(self):
        items = [{"content": "A", "status": "completed"}, {"content": "B", "status": "pending"}]
        steps = self.steps(reply("m1", plan_call("t1", items=items)), reply("m2"))
        self.assertEqual(steps, {"m1": "(before plan)", "m2": "(no step in progress)"})


class LargestResultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = transcripts.read_entries(SESSION)

    def test_biggest_first_with_tool_turn_and_step(self):
        top = token_report.largest_results(self.entries, 3)
        self.assertEqual([(r["tokens"], r["tool"], r["turn"], r["step"]) for r in top], [
            (200, "Read", 1, "2. Beta"),  # 800 characters
            (100, "Read", 1, "(before plan)"),  # 400 characters
            (75, "Bash", 1, "(before plan)")])  # 2 text blocks of 150 characters; the call set the plan

    def test_default_is_the_6_largest(self):
        self.assertEqual(len(token_report.largest_results(self.entries)), 6)

    def test_result_of_a_tool_use_not_in_the_file(self):
        unknown = [r for r in token_report.largest_results(self.entries, 99) if r["tokens"] == 10]
        self.assertEqual([(r["tool"], r["turn"], r["step"]) for r in unknown], [("?", "?", "?")])


class ReportTest(unittest.TestCase):
    def run_report(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = token_report.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_four_tables_with_totals(self):
        code, out, err = self.run_report(str(SESSION))
        lines = out.splitlines()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([x for x in lines if x.startswith("## ")], [
            "## Main session, per turn and plan step", "## Subagents", "## By model",
            "## Largest tool results in main session (stay in context for every later call)"])
        for row in [
            "| turn | step | calls | fresh in | cache write | cache read | output (thinking) | weight % | tool calls |",
            "|---:|---|---:|---:|---:|---:|---:|---:|---|",
            "| 1 | (before plan) | 2 | 11 | 1,100 | 1,000 | 50 (15) | 42.3 | 1×Read, 1×update_plan, 1×Bash |",
            "| 2 | 2. Echo | 1 | 2 | 0 | 1,500 | 25 (0) | 4.7 |  |",
            "| Review the diff | 2 | 7 | 200 | 200 | 150 (90) | 17.5 | general-purpose, model-big |",
            "| agent-two | 1 | 1 | 100 | 50 | 10 (0) | 4.4 | ?, model-small |",
            "| main: model-big | 9 | 23 | 1,220 | 10,200 | 210 (35) | 74.4 |",
            "| main: model-small | 1 | 3 | 0 | 1,200 | 20 (8) | 3.8 |",
            "| subagent: model-big | 2 | 7 | 200 | 200 | 150 (90) | 17.5 |",
            "| subagent: model-small | 1 | 1 | 100 | 50 | 10 (0) | 4.4 |",
            "| **total** | 13 | 34 | 1,520 | 11,650 | 390 (133) | 100.0 |",
            "| 200 | Read | 1 | 2. Beta |",
        ]:
            self.assertIn(row, lines)

    def test_pipe_in_a_step_name_does_not_break_the_table(self):
        plan = plan_call("t1", items=[{"content": "a|b", "status": "in_progress"}])
        with tempfile.TemporaryDirectory() as tmp:
            path = write(tmp, "s.jsonl", json.dumps(reply("m1", plan)), json.dumps(reply("m2")))
            code, out, _ = self.run_report(str(path))
        self.assertEqual(code, 0)
        self.assertIn("| 0 | 1. a\\|b | 1 |", out)

    def test_empty_file_exits_1_with_one_line_on_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_report(str(write(tmp, "empty.jsonl")))
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(len(err.splitlines()), 1)

    def test_file_without_api_calls_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(tmp, "s.jsonl", json.dumps({"type": "user", "message": {"content": "hi"}}))
            code, out, err = self.run_report(str(path))
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1))

    def test_missing_file_exits_1_with_one_line_on_stderr(self):
        code, out, err = self.run_report("/no/such/session.jsonl")
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1))

    def test_command_line_exit_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = write(tmp, "empty.jsonl")
            bad = subprocess.run([sys.executable, str(REPORT), str(empty)], capture_output=True, text=True)
        good = subprocess.run([sys.executable, str(REPORT), str(SESSION)], capture_output=True, text=True)
        self.assertEqual((bad.returncode, bad.stdout, len(bad.stderr.splitlines())), (1, "", 1))
        self.assertEqual((good.returncode, good.stderr), (0, ""))
        self.assertIn("| **total** | 13 |", good.stdout)

    def test_no_argument_reads_the_newest_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = pathlib.Path(tmp, "p1", "old.jsonl"), pathlib.Path(tmp, "p2", "new.jsonl")
            for path, source, when in ((old, SESSION, 1_000), (new, CALLS, 2_000)):
                path.parent.mkdir()
                shutil.copy(source, path)
                os.utime(path, (when, when))
            with mock.patch.object(token_report, "PROJECTS", pathlib.Path(tmp)):
                code, out, _ = self.run_report()
        self.assertEqual(code, 0)
        self.assertIn("| **total** | 3 | 8 | 520 | 3,400 | 180 (70) | 100.0 |", out)  # calls.jsonl, not session.jsonl

    def test_no_argument_and_no_sessions_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(token_report, "PROJECTS", pathlib.Path(tmp)):
            code, out, err = self.run_report()
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1))


if __name__ == "__main__":
    unittest.main()
