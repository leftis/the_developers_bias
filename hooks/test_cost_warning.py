"""Tests for cost_warning.py, on synthetic transcript entries (no real transcript text, paths or ids).

Run: python3 -m unittest discover hooks
"""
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
from datetime import datetime, timedelta, timezone
from unittest import mock

import cost_warning

HOOK = pathlib.Path(__file__).resolve().parent / "cost_warning.py"
TRANSCRIPTS = HOOK.parent.parent / "scripts" / "transcripts.py"
BASE = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)  # time of the first call in most tests
OLD = datetime(2020, 1, 1, 10, 0, tzinfo=timezone.utc)  # far before the real clock: any pause is long


def new_state():
    return {"call": None, "step": -1}


def stamp(at):
    return at.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def reply(mid, at, *, read=0, fresh=0, write_1h=0, write_5m=0, out=0):
    """One API reply as Claude Code writes it: an assistant line with usage."""
    usage = {
        "input_tokens": fresh,
        "output_tokens": out,
        "cache_read_input_tokens": read,
        "cache_creation": {"ephemeral_1h_input_tokens": write_1h, "ephemeral_5m_input_tokens": write_5m},
    }
    return {"type": "assistant", "timestamp": stamp(at), "message": {"id": mid, "model": "test-model", "usage": usage}}


def write_transcript(directory, entries):
    path = pathlib.Path(directory) / "session.jsonl"
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    return path


class HumanTextTest(unittest.TestCase):
    def test_plain_text_is_kept_stripped(self):
        self.assertEqual(cost_warning.human_text("  fix the bug \n"), "fix the bug")

    def test_system_reminder_blocks_are_removed(self):
        prompt = "<system-reminder>\nhook note\non two lines\n</system-reminder>\nfix the bug"
        self.assertEqual(cost_warning.human_text(prompt), "fix the bug")

    def test_only_system_reminder_is_none(self):
        self.assertIsNone(cost_warning.human_text("<system-reminder>x</system-reminder>\n"))

    def test_empty_or_not_text_is_none(self):
        for prompt in ("", "   ", None, 5):
            with self.subTest(prompt=prompt):
                self.assertIsNone(cost_warning.human_text(prompt))

    def test_slash_command_is_none(self):
        self.assertIsNone(cost_warning.human_text("/compact"))
        self.assertIsNone(cost_warning.human_text("<system-reminder>x</system-reminder>/compact"))

    def test_tag_at_start_is_none_except_pasted(self):
        self.assertIsNone(cost_warning.human_text("<command-name>/clear</command-name>"))
        pasted = "<pasted_content>abc</pasted_content>"
        self.assertEqual(cost_warning.human_text(pasted), pasted)

    def test_app_notices_are_none(self):
        self.assertIsNone(cost_warning.human_text("[SYSTEM NOTIFICATION] background task done"))
        self.assertIsNone(cost_warning.human_text("Another Claude session finished"))

    def test_tag_inside_text_is_kept(self):
        self.assertEqual(cost_warning.human_text("why is <b> broken"), "why is <b> broken")


class DecideTest(unittest.TestCase):
    def test_new_session_without_api_call_is_silent(self):
        entries = [{"type": "user", "timestamp": stamp(BASE), "message": {"role": "user", "content": "hi"}}]
        self.assertEqual(cost_warning.decide(entries, "hi", new_state(), BASE), (None, new_state()))

    def test_app_message_is_never_stopped_and_state_is_kept(self):
        state = new_state()
        entries = [reply("m1", BASE, read=500_000)]
        self.assertEqual(cost_warning.decide(entries, None, state, BASE + timedelta(hours=2)), (None, state))

    def test_pause_over_60_min_with_big_context_stops(self):
        entries = [reply("m1", BASE, read=200_000)]
        out, state = cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(hours=2, minutes=10))
        self.assertEqual(out["decision"], "block")
        self.assertEqual(state, {"call": "m1", "step": -1})

    def test_same_call_again_is_not_stopped(self):
        entries = [reply("m1", BASE, read=200_000)]
        now = BASE + timedelta(hours=2, minutes=10)
        _, state = cost_warning.decide(entries, "fix it", new_state(), now)
        self.assertEqual(cost_warning.decide(entries, "fix it", state, now), (None, state))

    def test_exactly_60_min_is_not_a_pause(self):
        entries = [reply("m1", BASE, read=200_000)]
        self.assertIsNone(cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(minutes=60))[0])

    def test_exactly_150k_is_not_big(self):
        entries = [reply("m1", BASE, read=150_000)]
        self.assertIsNone(cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(hours=3))[0])

    def test_150001_tokens_with_pause_stops(self):
        entries = [reply("m1", BASE, read=150_001)]
        out, _ = cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(hours=3))
        self.assertEqual(out["decision"], "block")

    def test_stops_again_after_new_call_and_new_pause(self):
        first = [reply("m1", BASE, read=200_000)]
        _, state = cost_warning.decide(first, "a", new_state(), BASE + timedelta(hours=2))
        both = first + [reply("m2", BASE + timedelta(hours=3), read=210_000)]
        out, state = cost_warning.decide(both, "b", state, BASE + timedelta(hours=5))
        self.assertEqual(out["decision"], "block")
        self.assertEqual(state["call"], "m2")

    def test_pause_counts_from_latest_line_of_last_call(self):
        entries = [reply("m1", BASE, read=200_000), reply("m1", BASE + timedelta(minutes=50), read=200_000)]
        self.assertIsNone(cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(minutes=61))[0])

    def test_text_at_400k_not_at_450k_again_at_500k(self):
        state = new_state()
        one = [reply("m1", BASE, read=400_000)]
        out, state = cost_warning.decide(one, "a", state, BASE + timedelta(minutes=1))
        self.assertIn("systemMessage", out)
        two = one + [reply("m2", BASE + timedelta(minutes=2), read=450_000)]
        out, state = cost_warning.decide(two, "b", state, BASE + timedelta(minutes=3))
        self.assertIsNone(out)
        three = two + [reply("m3", BASE + timedelta(minutes=4), read=500_000)]
        out, state = cost_warning.decide(three, "c", state, BASE + timedelta(minutes=5))
        self.assertIn("systemMessage", out)
        self.assertEqual(state["step"], 1)

    def test_text_again_after_context_drops(self):
        state = new_state()
        big = [reply("m1", BASE, read=500_000)]
        out, state = cost_warning.decide(big, "a", state, BASE + timedelta(minutes=1))
        self.assertIn("systemMessage", out)
        small = big + [reply("m2", BASE + timedelta(minutes=2), read=350_000)]
        out, state = cost_warning.decide(small, "b", state, BASE + timedelta(minutes=3))
        self.assertIsNone(out)
        self.assertEqual(state["step"], -1)
        again = small + [reply("m3", BASE + timedelta(minutes=4), read=420_000)]
        out, _ = cost_warning.decide(again, "c", state, BASE + timedelta(minutes=5))
        self.assertIn("systemMessage", out)

    def test_stop_at_450k_stores_step_so_second_send_is_silent(self):
        entries = [reply("m1", BASE, read=450_000)]
        out, state = cost_warning.decide(entries, "a", new_state(), BASE + timedelta(hours=2))
        self.assertEqual(out["decision"], "block")
        self.assertEqual(state["step"], 0)
        self.assertIsNone(cost_warning.decide(entries, "a", state, BASE + timedelta(hours=2))[0])

    def test_stop_text_word_for_word(self):
        entries = [reply("m1", BASE, read=285_000, out=1_000)]
        out, _ = cost_warning.decide(entries, "fix the bug", new_state(), BASE + timedelta(hours=2, minutes=10))
        self.assertEqual(out, {
            "decision": "block",
            "reason": "Cost warning: pause of 2 h 10 min, so the cache is gone. Sending this writes 286k tokens "
                      "again = about 572k units = 5 new sessions. Cheaper: new session with a short summary. "
                      "To continue here, send it again.\n\nYour message:\nfix the bug",
        })

    def test_five_minute_cache_write_uses_1_25(self):
        entries = [reply("m1", BASE, write_5m=287_000, out=1_000)]
        out, _ = cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(hours=2, minutes=10))
        self.assertIn("Sending this writes 288k tokens again = about 360k units = 3 new sessions.", out["reason"])

    def test_one_new_session_has_no_s(self):
        entries = [reply("m1", BASE, read=285_000, out=1_000)]
        with mock.patch.object(cost_warning, "NEW_SESSION_UNITS", 10**9):
            out, _ = cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(hours=2))
        self.assertIn("= 1 new session. Cheaper", out["reason"])

    def test_big_context_text_word_for_word(self):
        entries = [reply("m1", BASE, read=450_000)]
        out, _ = cost_warning.decide(entries, "fix it", new_state(), BASE + timedelta(minutes=1))
        self.assertEqual(out, {"systemMessage": "Cost warning: context is 450k tokens. Every call re-reads it = "
                                                "about 45k units per call. Topic finished? A new session is cheaper."})


class HookRunTest(unittest.TestCase):
    """Runs with HOME in a temp folder, so nothing is written under the real ~/.claude/."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def hook(self, stdin):
        """Runs main() with `stdin` as its input and returns what it printed."""
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), contextlib.redirect_stdout(out):
            cost_warning.main()
        return out.getvalue()


class RunTest(HookRunTest):
    def setUp(self):
        super().setUp()
        self.state_dir = self.tmp / "missing" / "state"
        transcript = write_transcript(self.tmp, [reply("m1", BASE, read=450_000)])
        self.data = {"prompt": "fix it", "session_id": "s-1", "transcript_path": str(transcript)}

    def test_missing_state_folder_is_created_and_holds_the_step(self):
        out = cost_warning.run(self.data, self.state_dir, BASE + timedelta(minutes=1))
        self.assertIn("systemMessage", out)
        self.assertEqual(json.loads((self.state_dir / "s-1.json").read_text()), {"call": None, "step": 0})

    def test_stop_stores_the_call_id(self):
        out = cost_warning.run(self.data, self.state_dir, BASE + timedelta(hours=2))
        self.assertEqual(out["decision"], "block")
        self.assertEqual(json.loads((self.state_dir / "s-1.json").read_text())["call"], "m1")

    def test_broken_or_wrong_state_file_counts_as_new(self):
        for content in ("{not json", '["x"]', '{"call": 5, "step": "a"}'):
            with self.subTest(content=content):
                self.state_dir.mkdir(parents=True, exist_ok=True)
                (self.state_dir / "s-1.json").write_text(content)
                out = cost_warning.run(self.data, self.state_dir, BASE + timedelta(hours=2))
                self.assertEqual(out["decision"], "block")

    def test_session_id_with_other_characters_is_silent(self):
        for session_id in ("../x", "a b", "", "s.1", None):
            with self.subTest(session_id=session_id):
                data = dict(self.data, session_id=session_id)
                self.assertIsNone(cost_warning.run(data, self.state_dir, BASE + timedelta(hours=2)))
        self.assertFalse(self.state_dir.exists())

    def test_app_message_is_silent_and_writes_nothing(self):
        data = dict(self.data, prompt="[SYSTEM NOTIFICATION] background task done")
        self.assertIsNone(cost_warning.run(data, self.state_dir, BASE + timedelta(hours=2)))
        self.assertFalse(self.state_dir.exists())


class MainTest(HookRunTest):
    def stdin_for(self, entries, prompt="fix it"):
        transcript = write_transcript(self.tmp, entries)
        return json.dumps({"prompt": prompt, "session_id": "s-1", "transcript_path": str(transcript)})

    def test_stop_prints_block_json(self):
        out = json.loads(self.hook(self.stdin_for([reply("m1", OLD, read=200_000)])))
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["reason"].startswith("Cost warning: pause of "))

    def test_big_context_prints_system_message_json(self):
        now = datetime.now(timezone.utc)
        out = json.loads(self.hook(self.stdin_for([reply("m1", now, read=450_000)])))
        self.assertEqual(out, {"systemMessage": "Cost warning: context is 450k tokens. Every call re-reads it = "
                                                "about 45k units per call. Topic finished? A new session is cheaper."})

    def test_state_that_cannot_be_written_stays_silent(self):
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "cost-warning").write_text("a file where the state folder should be")
        self.assertEqual(self.hook(self.stdin_for([reply("m1", OLD, read=200_000)])), "")

    def test_empty_or_broken_stdin_is_silent(self):
        for stdin in ("", "{not json", "[1, 2]"):
            with self.subTest(stdin=stdin):
                self.assertEqual(self.hook(stdin), "")

    def test_missing_transcript_is_silent(self):
        stdin = json.dumps({"prompt": "fix it", "session_id": "s-1", "transcript_path": str(self.tmp / "none.jsonl")})
        self.assertEqual(self.hook(stdin), "")

    def test_script_prints_nothing_and_exits_0_on_bad_input(self):
        missing = json.dumps({"prompt": "fix it", "session_id": "s-1", "transcript_path": str(self.tmp / "none.jsonl")})
        for stdin in ("", "{not json", missing):
            with self.subTest(stdin=stdin[:12]):
                result = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                                        text=True, env=os.environ.copy())
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_copy_next_to_transcripts_py_runs(self):
        folder = self.tmp / "installed"
        folder.mkdir()
        shutil.copy(HOOK, folder / "cost_warning.py")
        shutil.copy(TRANSCRIPTS, folder / "transcripts.py")
        transcript = write_transcript(folder, [reply("m1", OLD, read=200_000)])
        stdin = json.dumps({"prompt": "fix it", "session_id": "s-1", "transcript_path": str(transcript)})
        result = subprocess.run([sys.executable, str(folder / "cost_warning.py")], input=stdin,
                                capture_output=True, text=True, env=os.environ.copy())
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["decision"], "block")


if __name__ == "__main__":
    unittest.main()
