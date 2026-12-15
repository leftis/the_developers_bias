#!/usr/bin/env python3
"""Cost warning before a message: long pause or big context. Hook for UserPromptSubmit.

Reads the event (JSON) on stdin. Prints a decision only for an expensive message from the owner:
- pause over 60 min and context over 150k: the message is stopped, once per call. The reason
  repeats the owner's text, so the owner can send it again.
- context of 400k or more: a text, then again at each further 100k. The message goes through.
Messages made by the app and slash commands are never stopped. Any error: print nothing, exit 0.

Standard library only. No LLM call. Reads the transcript only. The state file holds call id + step.
Run: python3 hooks/cost_warning.py < event.json
"""
import json
import pathlib
import re
import sys
from datetime import datetime, timedelta, timezone

HERE = pathlib.Path(__file__).resolve().parent
# Repo: scripts/transcripts.py. Installed copy: transcripts.py next to this file, found via sys.path[0].
sys.path.append(str(HERE.parent / "scripts"))
try:
    import transcripts
except ImportError:  # no parser: stay silent
    transcripts = None

PAUSE_MINUTES = 60  # lifetime of the 1-hour prompt cache
PAUSE_CONTEXT = 150_000  # tokens: a stop only above this, smaller resends are cheap
BIG_CONTEXT = 400_000  # tokens: the text starts here
STEP = 100_000  # tokens: the next text after each further step
NEW_SESSION_UNITS = 113_000  # median first call of a session, 2026-12-15

SYSTEM_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")


def human_text(prompt):
    """The owner's text, or None for an app message, a command or an empty message."""
    if not isinstance(prompt, str):
        return None
    text = SYSTEM_REMINDER.sub("", prompt).strip()
    if not text or text.startswith("/"):
        return None
    if text.startswith("<") and not text.startswith("<pasted"):
        return None
    if text.startswith(("[SYSTEM NOTIFICATION", "Another Claude session")):
        return None
    return text


def decide(entries, text, state, now):
    """(output or None, new state). No file access and no clock: all come in as arguments."""
    calls = transcripts.api_calls(entries)
    if text is None or not calls:
        return None, state
    last = calls[-1]
    context = last["context"] + last["out"]
    pause = now - _latest_time(entries, last["id"])
    step = (context - BIG_CONTEXT) // STEP if context >= BIG_CONTEXT else -1
    if pause > timedelta(minutes=PAUSE_MINUTES) and context > PAUSE_CONTEXT and state["call"] != last["id"]:
        reason = _stop_text(pause, context, last) + "\n\nYour message:\n" + text
        return {"decision": "block", "reason": reason}, {"call": last["id"], "step": step}
    if step > state["step"]:
        return {"systemMessage": _big_text(context)}, {"call": state["call"], "step": step}
    return None, {"call": state["call"], "step": step}


def run(data, state_dir, now):
    """The hook output (a dict) or None. The state is saved before the output is returned."""
    text = human_text(data.get("prompt"))
    session_id = data.get("session_id")
    if text is None or not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return None
    entries = transcripts.read_entries(data["transcript_path"])
    output, state = decide(entries, text, _load_state(state_dir, session_id), now)
    _save_state(state_dir, session_id, state)
    return output


def main():
    try:
        state_dir = pathlib.Path.home() / ".claude" / "cost-warning" / "state"
        output = run(json.load(sys.stdin), state_dir, datetime.now(timezone.utc))
        if output is not None:
            print(json.dumps(output))
    except Exception:  # any error: print nothing, the message goes through
        pass


def _latest_time(entries, mid):
    """Latest timestamp of the lines that belong to API call `mid`."""
    times = [_parse(e["timestamp"]) for e in entries
             if isinstance(e.get("timestamp"), str) and isinstance(e.get("message"), dict)
             and e["message"].get("id") == mid]
    return max(times)  # no such line raises ValueError: silent


def _parse(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _stop_text(pause, context, last):
    weight = transcripts.WEIGHTS["write_5m" if last["write_5m"] > last["write_1h"] else "write_1h"]
    units = context * weight
    sessions = max(1, round(units / NEW_SESSION_UNITS))
    return (f"Cost warning: pause of {_pause(pause)}, so the cache is gone. Sending this writes {_k(context)} "
            f"tokens again = about {_k(units)} units = {sessions} new "
            f"{'session' if sessions == 1 else 'sessions'}. Cheaper: new session with a short summary. "
            "To continue here, send it again.")


def _big_text(context):
    return (f"Cost warning: context is {_k(context)} tokens. Every call re-reads it = about "
            f"{_k(context * transcripts.WEIGHTS['read'])} units per call. Topic finished? A new session is cheaper.")


def _pause(pause):
    minutes = int(pause.total_seconds() // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h {minutes % 60} min"


def _k(tokens):
    return f"{round(tokens / 1000)}k"


def _load_state(state_dir, session_id):
    """The saved state, or the new-session state when the file is missing or broken."""
    try:
        saved = json.loads((state_dir / f"{session_id}.json").read_text(encoding="utf-8"))
        if isinstance(saved["step"], int) and (saved["call"] is None or isinstance(saved["call"], str)):
            return {"call": saved["call"], "step": saved["step"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"call": None, "step": -1}


def _save_state(state_dir, session_id, state):
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / f"{session_id}.json").write_text(json.dumps(state), encoding="utf-8")


if __name__ == "__main__":
    main()
