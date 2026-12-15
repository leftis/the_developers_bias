# 001 Cost warning for big or paused sessions

Issue: to create by owner · Track: Planned · Status: T1 done, T2 building · Approved: owner, 2026-12-15, with all
recommended answers. New T2 approved by owner, 2026-12-15.

## Change, 2026-12-15: new target for T2 (owner's OK)

Before: T2 = question before each subagent. Now: T2 = warning before owner's message is sent, when context
is big or cache is gone.

Why: all transcripts, 2026-09-15 to 2026-12-15, each API call counted once (174 main sessions, 137 subagent
runs):

| What | Share of all units |
|---|---:|
| re-read context from cache | 65% |
| context written again after pause over 60 min | 8% |
| subagents | 7% |
| new text | 7% |
| output: text + tool calls | 5% |
| output: thinking | 4% |
| context written again, other reasons | 3% |
| session start | 2% |

- Calls with context over 400k = 30% of calls, 50% of main-session units.
- First call after pause over 60 min: 135 times, median 510k units. First call of new session: median 113k.
- Re-reading only the part of context above 200k = 29% of all units.
- One-call formula: median error 7%, 96% within ±50% (25,883 calls).
- Subagent estimate from history: typical error factor 1.53 (100 runs). Task text, prompt size or project
  added no clear gain.
- Continued sessions copy earlier calls into a new file (4,247 calls). Sum over files -> count each
  `message.id` once.

Display test, 2026-12-15, desktop app (seen by owner) + command line:

- `{"decision": "block", "reason": "..."}` -> message stopped, reason shown.
- `{"systemMessage": "..."}` -> message sent, text shown.
- Desktop app runs hooks from `~/.claude/settings.json`, not from a project's `.claude/settings.json`.
- Hook file missing -> `python3` exit 2 -> Claude Code stops the message. So: check that file exists first.

## Triage

| | Score | Why |
|---|---|---|
| Blast radius | 1 | hook runs on every message in every session |
| Risk | 1 | can stop a message; any error -> message goes through |
| Complexity | 1 | first hook in repo; transcript format internal, undocumented |
| Size | 0 | each task under 400 non-test lines |
| **Total** | 3 | -> Planned |

## Problem

- Token cost visible only after. [fact] 65% of all units = re-reading context, 8% = writing it again after
  pause (table above).
- Owner wants: cost known before it happens, cheaper way named.

## Outcome

- Message after pause over 60 min, context over 150k: stopped once, shows cost vs new session. Second send
  goes through.
- Context over 400k, then again at each further 100k: text shown, message not stopped.
- Messages made by app (background results, notes from other sessions): never stopped, no text.
- After session: report per turn, plan step, model, subagent (`scripts/token_report.py`, T1).
- On owner's history (70 days with activity): about 1.0 stop + 1.5 texts per day.

## Tasks

| # | Task | Files | Check | Demo | Status |
|---|---|---|---|---|---|
| T1 | parser + report | `scripts/transcripts.py`, `scripts/token_report.py`, tests, fixtures | `python3 -m unittest discover scripts` | report on real session | done: `f1dbae0`, `804ce37` |
| T2 | warning logic | `hooks/cost_warning.py`, `hooks/test_cost_warning.py`, `CHANGELOG.md` | `python3 -m unittest discover hooks` | hook JSON + real big transcript -> stopped once, then silent | building |
| T3 | install | `scripts/merge_settings.py` + test, `install.sh`, `settings/settings.json`, `FRAMEWORK.md`, `README.md`, `CHANGELOG.md` | on temporary copy: our hook added once, other hooks kept, second run changes nothing | real session after pause -> warning | not Ready: details after T2 |

Order: T1 -> T2 -> T3.

## T2 details

`hooks/cost_warning.py`, event `UserPromptSubmit`, Python stdlib only. Parser from `scripts/transcripts.py`:
`sys.path.append(str(HERE.parent / "scripts"))`; installed copy has `transcripts.py` next to it.

Input (JSON on stdin, seen in both tests): `prompt`, `session_id`, `transcript_path`.

Constants, each with one-line why:

- `PAUSE_MINUTES = 60`: lifetime of 1-hour cache.
- `PAUSE_CONTEXT = 150_000`, `BIG_CONTEXT = 400_000`, `STEP = 100_000`: tokens; about 2.5 warnings per day.
- `NEW_SESSION_UNITS = 113_000`: median first call of a session, 2026-12-15.

Functions:

- `human_text(prompt)` -> owner's text, or `None` = silent. Remove all `<system-reminder>...</system-reminder>`
  blocks, strip spaces. `None` if nothing is left, or text starts with:
  - `<`, except `<pasted`
  - `[SYSTEM NOTIFICATION` or `Another Claude session`
  - `/` (commands: `/compact` must never be stopped)
- `decide(entries, text, state, now)` -> `(output or None, new state)`. No files, no clock inside.
  - No API call in `entries` -> `(None, state)` (new session).
  - `last` = last of `api_calls(entries)`. `context = last["context"] + last["out"]`.
  - `pause` = `now` minus latest `timestamp` of lines with `last["id"]`.
  - `step = (context - BIG_CONTEXT) // STEP` if `context >= BIG_CONTEXT`, else `-1`.
  - New state, always: `{"call": <id of last call a message was stopped after, or None>, "step": step}`. So a
    smaller context after `/compact` lowers `step`, and the text can appear again later.
  1. Stop: `pause > PAUSE_MINUTES`, `context > PAUSE_CONTEXT`, `state["call"] != last["id"]` -> `decision`
     `block`; new state `call = last["id"]`.
  2. Else text: `step > state["step"]` -> `systemMessage`.
- `run(data, state_dir, now)` -> output or `None`. Reads transcript + state, writes state, then returns output.
  - State file `<state_dir>/<session_id>.json`. `session_id` with other characters than letters, digits, `-`,
    `_` -> `None`. No file or broken file -> `{"call": None, "step": -1}`.
  - State can't be written -> exception -> silent. Reason: without memory every send would be stopped.
- `main()`: stdin -> `run(data, ~/.claude/cost-warning/state, now in UTC)` -> prints JSON. Every exception
  caught: no output, exit 0. Never stops a message because of an own error.

Texts (numbers as `286k`; pause as `2 h 10 min` or `75 min` below 2 h):

1. `Cost warning: pause of <pause>, so the cache is gone. Sending this writes <context> tokens again = about
   <units> units = <n> new sessions. Cheaper: new session with a short summary. To continue here, send it
   again.` + empty line + `Your message:` + new line + owner's text. Reason: app may clear the text box.
   - `units = context * 2.0` (1-hour cache write), or `* 1.25` if `last["write_5m"] > last["write_1h"]`. Use
     `WEIGHTS`. `n = max(1, round(units / NEW_SESSION_UNITS))`; `1 new session` without `s`.
2. `Cost warning: context is <context> tokens. Every call re-reads it = about <context * 0.1> units per call.
   Topic finished? A new session is cheaper.`

Tests first (`unittest`, entries built in test, no real transcript text): every `human_text` case; new session;
stop, then same call -> no stop; stop again after a new call + new pause; 60 min exactly -> no stop; 150k
exactly -> no stop; text at 400k, not again at 450k, again at 500k; smaller context, then text again; stop at
450k stores step -> no text on second send; 5-minute weight; both texts word for word; state folder missing ->
created; state not writable -> silent; broken state file; broken stdin -> no output, exit 0; unknown session id
characters.

Speed limit 1 s. [fact] biggest transcript today: 32 MB, 737 calls -> 0.14 s.

## T3 rules known now

- `merge_settings.py` replaces each top-level key as a whole -> `hooks` in `settings/settings.json` would delete
  owner's other hooks. Merge per event: add ours once, replace older version of ours, keep all others.
- Command: `test -f "$HOME/.claude/cost-warning/cost_warning.py" && python3
  "$HOME/.claude/cost-warning/cost_warning.py" || true`.
- `install.sh` copies `cost_warning.py` + `transcripts.py` to `~/.claude/cost-warning/`. Copy, not link: repo
  can be on a branch without the hook.

## T1 details

`scripts/transcripts.py`: parser, no printing, Python stdlib only. T2 reuses it.

- `WEIGHTS = {"fresh": 1.0, "write_1h": 2.0, "write_5m": 1.25, "read": 0.1, "out": 5.0}`
- `read_entries(path)` → list of dicts, one per line; invalid JSON line skipped.
- `api_calls(entries)` → list of dicts in file order: `id`, `model`, `fresh`, `write_1h`, `write_5m`,
  `read`, `out`, `thinking`, `context` (fresh + writes + read), `units` (weighted sum).
  - One per `message.id`. Repeated id → keep usage with largest `output_tokens`.
  - No `cache_creation` object → `cache_creation_input_tokens` counts as `write_5m`.
  - Model `<synthetic>` (messages made by app, no API call) skipped.
- `subagents(session_path)` → list of dicts: `description`, `agent_type`, `calls`. Source:
  `<session path without .jsonl>/subagents/*.jsonl` + `<same name>.meta.json` (keys `description`,
  `agentType`). No folder → empty list. No meta file → file name + `?`.

`scripts/token_report.py [session.jsonl]`: no argument → newest `~/.claude/projects/*/*.jsonl`.

- Prints 4 Markdown tables: per turn + plan step; subagents; totals by model + total row; 6 largest tool
  results. Columns: calls, fresh in, cache write, cache read, output (thinking), weight %.
- `group_by_step(entries)` → ordered list of dicts: `turn`, `step`, `calls`, `tools` (Counter).
  - Step = step in progress when call was made, from `mcp__ccd_turn__update_plan` inputs: `items` (status
    `in_progress`), `advance`, `start` (counted from 1). `(before plan)` only while no plan exists. Plan
    exists, no step in progress (`advance` past the last step, `items` without `in_progress`) →
    `(no step in progress)` (decided 2026-12-15).
  - Turn = user entry with text and without `tool_result`. Counts only if an API call came since last turn.
- Tool result size = characters // 4.
- Missing file or no API calls → 1 line on stderr, exit 1.

Tests first (`unittest`, synthetic fixtures): repeated id; 1h vs 5m writes; no `cache_creation`;
`<synthetic>`; invalid line; step after `items`, `advance`, `start`; split user message = 1 turn; subagent
with + without meta; exit 1 on empty file.

## Out of scope

- Question before subagents: 7% of cost.
- LLM estimates: slower, costlier, less accurate (spike).
- Dollars, plan-limit percent: prices not checked.
- 5-minute cache with pause of 5-60 min: under 2% of main-session units.
- `claude -p --continue` after a pause: can be stopped once. Rare; plain `claude -p` = new session = silent.
- Opening a new session or writing the summary for owner. Cleaning old state files (about 60 bytes each).

## Constraints

- No LLM call in hook; < 1 s; Python stdlib only.
- Any error or unknown transcript format -> silent, message goes through.
- Transcripts read only. State file holds call id + step, nothing else. Output holds numbers + owner's message.
- Always-loaded rules budget nearly full -> no new always-loaded rule text here.
- `install.sh` uses `rsync --delete` -> erases installed rules not yet merged. Real install only after pending
  branches are merged.

## Open questions

None for T2. Earlier answers about the subagent question (200k limit and so on) no longer apply. GitHub issue:
yes, owner creates it.

## Regression risks

| Risk | Protection | Rollback |
|---|---|---|
| every message stopped (bug, missing file) | state written before stop; errors silent; command checks file | remove our entry from `~/.claude/settings.json` |
| app-made message stopped -> background work halts | `human_text` + tests | same |
| typed text lost after stop | owner's text repeated in the reason | - |
| format change in app update | silent | - |

## Spike results, 2026-12-15 (throwaway code, deleted)

| | formula, no LLM | Haiku via `claude -p` |
|---|---|---|
| cost per estimate | 0 tokens | $0.022: 32.6k in + 30.8k out tokens |
| time | < 1 s | 143 s |
| one tool call (actual 60k units) | 49k (−19%) | 31k (−48%) |
| Opus review subagent (actual 754k) | 427k (−43%) | 200k (−73%) |
| per-call backtest, 35 calls | median error 31%, 80% within ±50% | not run |

- Units = fresh-input-token equivalents: cache read 0.1×, 1h cache write 2×, 5m cache write 1.25×,
  output 5× [assumption: list-price ratios].
- Subagent history, all projects, 148 runs: general-purpose Opus median 20 calls, 427k units, p90
  1,407k; general-purpose Sonnet 12 calls, 187k; fork Opus 50 calls, 1,661k.
- Full history scan: 148 transcripts, 114 MB → 0.49 s. No cache file needed yet.

## Progress

Newest first. One entry per build session: did, check + result, learned, next session should know.

### 2026-12-15, T2: warning logic (branch `claude/gallant-grothendieck-90af7e`)

- Did: `hooks/cost_warning.py` (`human_text`, `decide`, `run`, `main`; 112 non-blank lines) and
  `hooks/test_cost_warning.py` (36 tests; synthetic entries; temp `HOME`). Tests first: import error
  before the code existed.
- Base fixed first: worktree was on `main`, without T1 and the plan. Fast-forward to `84a0a05`
  (T1 + T2 plan). No T1 file changed.
- Check + result: `discover hooks` 36 ok; `discover scripts` 42 ok; `scripts/check.py` ok. 10 planted
  bugs, one at a time: all caught by hook tests. Real data: biggest of 198 transcripts (32.4 MB, 737
  calls, last context 975k). Pause 2 h 10 min -> stop once; same input -> None. Pause 1 min -> text.
  Full stdin run 0.180 s. Empty stdin, broken JSON, missing transcript: no output, exit 0.
- Choices the plan left open:
  - Parser from `scripts/` (repo) or next to the hook (installed copy, via `sys.path[0]`). Import
    fails -> silent.
  - App message -> return before reading transcript or state. Background results never use up the
    text step.
  - `run()` raises on error (state not writable). `main()` catches all. No state, no stop.
  - Stop text always says 2 or more new sessions with current constants (stop needs context over
    150k). `1 new session` appears only if `NEW_SESSION_UNITS` changes.
  - State: one file per session, written on each owner message, also with no call yet.
- Next, T3: installer copies `cost_warning.py` and `transcripts.py` to `~/.claude/cost-warning/`.
  The hook creates `state/` on its first run. Not verified: desktop app run (needs T3); real
  `~/.claude/` (not written; tests use temp `HOME`).

### 2026-12-15, T1: reader + report (branch `claude/cost-hook-t1-token-report-cb50db`)

- Did: `scripts/transcripts.py` (`WEIGHTS`, `read_entries`, `api_calls`, `subagents`) and
  `scripts/token_report.py` (`group_by_step`, `largest_results`, 4 tables), synthetic fixtures, 42 tests.
  Choices the plan left open: `calls` in a `group_by_step` group = list of `api_calls` dicts; message
  without `id` skipped; no meta file -> `description` = file name without `.jsonl`, `agent_type` = `?`.
  Review follow-up: label `(no step in progress)`, `__pycache__/` in `.gitignore`.
- Check: `python3 -m unittest discover scripts` 42 ok; `python3 scripts/check.py` ok; 37 deliberate
  code breaks (one at a time), each fails at least 1 test. Real session (main + 1 subagent, 73 calls):
  all number columns and weight % equal to the prototype.
- Differs from prototype: `<synthetic>` and invalid lines skipped (none in that session); a tool
  after `update_plan` in the same reply stays in the reply's step (19 of 30 rows, 2 of 6 results);
  subagent table shows agent type, not tool count; total weight prints `100.0`; a plan with no step
  in progress gets `(no step in progress)`, not `(before plan)`.
- Learned: over 188 sessions, no read error; 72 `<synthetic>` lines (43 sessions, all 0 tokens); no
  invalid line, no line without `cache_creation`, no id with differing output: those rules guard
  formats not in use now. 19 of 148 subagent runs have no `.meta.json` (T2 must handle `?`). Meta also
  holds `model`, `toolUseId`, `finished`. `update_plan` also sends `done` (ignored).
- Next, T2: add `scripts/` to `sys.path`.
