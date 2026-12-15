#!/usr/bin/env python3
"""Token report for one Claude Code session: per turn and plan step, subagents, model, tool results.

Usage: python3 scripts/token_report.py [session.jsonl]
No argument: the newest ~/.claude/projects/*/*.jsonl. Subagent runs are read from <session>/subagents/.
Weight % = share of all weighted units (WEIGHTS in transcripts.py). Read only.
"""
import argparse
import collections
import pathlib
import sys

from transcripts import api_calls, read_entries, subagents

PROJECTS = pathlib.Path.home() / ".claude" / "projects"
PLAN_TOOL = "mcp__ccd_turn__update_plan"
BEFORE_PLAN = "(before plan)"
NO_STEP = "(no step in progress)"
CHARS_PER_TOKEN = 4  # rough size of one token in text
COLUMNS = ["calls", "fresh in", "cache write", "cache read", "output (thinking)", "weight %"]


def _blocks(message):
    """Content blocks of a message, as dicts. A plain string is one text block."""
    content = message.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content or [] if isinstance(block, dict)]


def _chars(content):
    """Characters of text in a tool result: a string, or a list of blocks."""
    if isinstance(content, str):
        return len(content)
    return sum(len(block.get("text", "")) for block in content or [] if isinstance(block, dict))


def _step(plan, current):
    """Label of the step in progress. BEFORE_PLAN while no plan exists; NO_STEP when a plan exists
    but no step is in progress (all done, or none started)."""
    if not plan:
        return BEFORE_PLAN
    if current is None or not 0 <= current < len(plan):
        return NO_STEP
    return f"{current + 1}. {plan[current]}"


def _plan_after(plan, current, args):
    """The plan (step texts) and the index of the step in progress after one update_plan call."""
    if "items" in args:
        plan = [item.get("content", "") for item in args["items"]]
        current = next(
            (n for n, item in enumerate(args["items"]) if item.get("status") == "in_progress"), None)
    if args.get("advance"):
        current = 0 if current is None else current + 1
    if "start" in args:
        current = args["start"] - 1
    return plan, current


def _walk(entries, calls):
    """Yields (entry, turn, step) for every user line and every line of an API call (id in `calls`).

    Step = plan step in progress when the call was made, from the update_plan calls: `items` (the
    step with status in_progress), `advance`, `start` (counted from 1); _step gives the label when
    there is no plan or no step in progress. All lines of one call get the turn and step of its
    first line: a plan update inside a reply changes only later calls.
    Turn = user line with text and no tool result, counted only if an API call came since the last
    turn, so one message split over several lines is one turn.
    """
    plan, current, turn, answered, first = [], None, 0, True, {}
    for entry in entries:
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        if entry.get("type") == "user":
            kinds = {block.get("type") for block in _blocks(message)}
            if answered and "text" in kinds and "tool_result" not in kinds:
                turn, answered = turn + 1, False
            yield entry, turn, _step(plan, current)
        elif entry.get("type") == "assistant" and message.get("id") in calls:
            answered = True
            at_turn, at_step = first.setdefault(message["id"], (turn, _step(plan, current)))
            yield entry, at_turn, at_step
            for block in _blocks(message):
                if block.get("type") == "tool_use" and block.get("name") == PLAN_TOOL:
                    plan, current = _plan_after(plan, current, block.get("input") or {})


def group_by_step(entries):
    """One dict per (turn, step), in order of the first call: turn, step, calls (api_calls dicts),
    tools (Counter: tool name without MCP prefix -> uses)."""
    calls = {call["id"]: call for call in api_calls(entries)}
    groups, counted = {}, set()
    for entry, turn, step in _walk(entries, calls):
        if entry["type"] != "assistant":
            continue
        group = groups.setdefault((turn, step), {"turn": turn, "step": step, "calls": [],
                                                 "tools": collections.Counter()})
        mid = entry["message"]["id"]
        if mid not in counted:
            counted.add(mid)
            group["calls"].append(calls[mid])
        for block in _blocks(entry["message"]):
            if block.get("type") == "tool_use":
                group["tools"][block["name"].replace("mcp__", "").split("__")[-1]] += 1
    return list(groups.values())


def largest_results(entries, count=6):
    """The largest tool results, biggest first: dicts with tokens (characters // 4), tool, and the
    turn and step of the call that used the tool ("?" if that call is not in the file)."""
    calls = {call["id"] for call in api_calls(entries)}
    used, results = {}, []  # tool_use id -> (tool, turn, step)
    for entry, turn, step in _walk(entries, calls):
        for block in _blocks(entry["message"]):
            if block.get("type") == "tool_use":
                used[block["id"]] = (block["name"], turn, step)
            elif block.get("type") == "tool_result":
                tool, used_turn, used_step = used.get(block.get("tool_use_id"), ("?", "?", "?"))
                size = _chars(block.get("content")) // CHARS_PER_TOKEN
                results.append({"tokens": size, "tool": tool, "turn": used_turn, "step": used_step})
    return sorted(results, key=lambda result: result["tokens"], reverse=True)[:count]


def _cell(text):
    """Text for one table cell: one line, `|` escaped."""
    return " ".join(str(text).split()).replace("|", "\\|")


def _numbers(calls, total):
    """The cells for COLUMNS from a list of API calls. total = weighted units of the whole session."""
    def s(key):
        return sum(call[key] for call in calls)
    share = 100 * s("units") / total if total else 0
    return [len(calls), f"{s('fresh'):,}", f"{s('write_1h') + s('write_5m'):,}", f"{s('read'):,}",
            f"{s('out'):,} ({s('thinking'):,})", f"{share:.1f}"]


def _table(title, headers, align, rows):
    """A Markdown table under a heading. align: one letter per column, l = left, r = right."""
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join("---:" if a == "r" else "---" for a in align) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return f"## {title}\n\n" + "\n".join(lines)


def print_report(groups, runs, results):
    """Prints the four tables: per turn and step (group_by_step), subagents (subagents), by model,
    largest tool results (largest_results)."""
    main_calls = [call for group in groups for call in group["calls"]]
    sub_calls = [call for run in runs for call in run["calls"]]
    total = sum(call["units"] for call in main_calls + sub_calls)
    steps = [[g["turn"], _cell(g["step"]), *_numbers(g["calls"], total),
              ", ".join(f"{n}×{name}" for name, n in g["tools"].most_common(4))] for g in groups]
    agents = [[_cell(r["description"]), *_numbers(r["calls"], total),
               _cell(", ".join([str(r["agent_type"]), *sorted({str(c["model"]) for c in r["calls"]})]))]
              for r in runs]
    models = collections.defaultdict(list)
    for who, calls in (("main", main_calls), ("subagent", sub_calls)):
        for call in calls:
            models[f"{who}: {call['model']}"].append(call)
    by_model = [[name, *_numbers(calls, total)] for name, calls in sorted(models.items())]
    by_model.append(["**total**", *_numbers(main_calls + sub_calls, total)])
    biggest = [[f"{r['tokens']:,}", r["tool"].replace("mcp__", ""), r["turn"], _cell(r["step"])]
               for r in results]
    print("\n\n".join([
        _table("Main session, per turn and plan step", ["turn", "step", *COLUMNS, "tool calls"],
               "rl" + "r" * 6 + "l", steps),
        _table("Subagents", ["subagent", *COLUMNS, "agent type, model"], "l" + "r" * 6 + "l", agents),
        _table("By model", ["model", *COLUMNS], "l" + "r" * 6, by_model),
        _table("Largest tool results in main session (stay in context for every later call)",
               ["~tokens", "tool", "turn", "step"], "rlrl", biggest),
    ]))


def newest_session():
    """The newest session file under PROJECTS, or None."""
    return max(PROJECTS.glob("*/*.jsonl"), key=lambda path: path.stat().st_mtime, default=None)


def _fail(message):
    print(f"token_report: {message}", file=sys.stderr)
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session", nargs="?", help="session .jsonl file; default: the newest one")
    args = parser.parse_args(argv)
    path = pathlib.Path(args.session) if args.session else newest_session()
    if path is None:
        return _fail(f"no session found in {PROJECTS}")
    try:
        entries = read_entries(path)
    except OSError as err:
        return _fail(f"cannot read {path}: {err.strerror}")
    if not api_calls(entries):
        return _fail(f"no API calls in {path}")
    print_report(group_by_step(entries), subagents(path), largest_results(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
