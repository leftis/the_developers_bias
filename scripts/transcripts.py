"""Reads Claude Code session transcripts (JSONL files). Read only, no printing, standard library only.

The transcript format is internal to Claude Code and can change with an app update. Code that
uses this module must treat odd input as "no data", not as an error.
"""
import json
import pathlib

# Weights against 1 fresh input token. [assumption] list-price ratios: cache read 0.1x,
# 1-hour cache write 2x, 5-minute cache write 1.25x, output 5x.
WEIGHTS = {"fresh": 1.0, "write_1h": 2.0, "write_5m": 1.25, "read": 0.1, "out": 5.0}
SYNTHETIC = "<synthetic>"  # model of messages the app writes itself: no API call


def read_entries(path):
    """One dict per line, in file order. A line that is not a JSON object is skipped.

    A bad line is normal while the app writes: the last line can be cut, even inside a character.
    """
    entries = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


def api_calls(entries):
    """One dict per API call, in file order: id, model, fresh, write_1h, write_5m, read, out,
    thinking, context (fresh + writes + read) and units (weighted sum, see WEIGHTS).

    The lines of one reply share a message id. They are one call, with the usage that has the
    largest output. Skipped: `<synthetic>` messages and messages without an id.
    """
    best = {}  # message id -> (model, usage); a dict keeps the order of first appearance
    for entry in entries:
        message = entry.get("message")
        if entry.get("type") != "assistant" or not isinstance(message, dict):
            continue
        mid = message.get("id")
        if mid is None or message.get("model") == SYNTHETIC:
            continue
        usage = message.get("usage") or {}
        if mid not in best or usage.get("output_tokens", 0) > best[mid][1].get("output_tokens", 0):
            best[mid] = (message.get("model"), usage)
    return [_call(mid, model, usage) for mid, (model, usage) in best.items()]


def _call(mid, model, usage):
    cache = usage.get("cache_creation") or {}
    if cache:
        write_1h = cache.get("ephemeral_1h_input_tokens", 0)
        write_5m = cache.get("ephemeral_5m_input_tokens", 0)
    else:  # older format: one total, no split by cache lifetime
        write_1h, write_5m = 0, usage.get("cache_creation_input_tokens", 0)
    call = {
        "id": mid,
        "model": model,
        "fresh": usage.get("input_tokens", 0),
        "write_1h": write_1h,
        "write_5m": write_5m,
        "read": usage.get("cache_read_input_tokens", 0),
        "out": usage.get("output_tokens", 0),
        "thinking": (usage.get("output_tokens_details") or {}).get("thinking_tokens", 0),
    }
    call["context"] = call["fresh"] + call["write_1h"] + call["write_5m"] + call["read"]
    call["units"] = sum(call[key] * weight for key, weight in WEIGHTS.items())
    return call


def subagents(session_path):
    """Subagent runs of one session, sorted by file name: dicts with description, agent_type, calls.

    Files: `<session path without .jsonl>/subagents/<name>.jsonl` and `<name>.meta.json` (keys
    `description`, `agentType`). No meta file: description = file name, agent_type = "?".
    `calls` = api_calls() of the run. No folder: empty list.
    """
    session = pathlib.Path(session_path)
    runs = []
    for path in sorted((session.parent / session.stem / "subagents").glob("*.jsonl")):
        meta = _read_meta(path.with_suffix(".meta.json"))
        runs.append({
            "description": meta.get("description", path.stem),
            "agent_type": meta.get("agentType", "?"),
            "calls": api_calls(read_entries(path)),
        })
    return runs


def _read_meta(path):
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}
