# 001 Cost estimate before expensive agent actions

Issue: to create by owner · Track: Planned · Status: Building, T1 · Approved: owner, 2026-12-15, with all
recommended answers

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

Sections below still describe old T2. Rewritten after display test (how desktop app shows a
`UserPromptSubmit` message).

## Triage

| | Score | Why |
|---|---|---|
| Blast radius | 1 | new hook + script + `settings/settings.json` |
| Risk | 1 | new prompt before subagents; any error → allow |
| Complexity | 1 | first hook in repo; transcript format internal, undocumented |
| Size | 0 | ~300 non-test lines, ≤ 8 files |
| **Total** | 3 | → Planned |

## Problem

- Token spend visible only after. [fact] Session 2026-12-15: 1 Opus review subagent = 40% of weighted
  spend, for 30-line diff. Thinking = 80% of output tokens. Each call re-read 200–280k cached tokens.
- Owner wants: cost known before action; command for owner instead, when cheaper.

## Outcome

- Before each `Agent` call (subagent, fork): estimate from history, no LLM, < 1 s. Above threshold →
  owner asked allow/deny, estimate shown. Below → silent.
- After session: report per turn, plan step, model, subagent (`scripts/token_report.py`).
- Proof: unit tests on synthetic fixture transcripts; demo = real session, start subagent → prompt
  with estimate.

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

## Design

- `hooks/cost_estimate.py`: `PreToolUse`, matcher `Agent`. Reads `transcript_path`,
  `tool_input.subagent_type`, `tool_input.model` from hook input [to verify field names].
- Estimate = median + p90 units for (agent type, model) from
  `~/.claude/projects/*/*/subagents/*.jsonl` + `.meta.json`. No model in input → session's model.
- Also shows one call now = last context × 0.1 + median growth × write weight + median output × 5.
- Above threshold → `permissionDecision: "ask"`, reason with numbers [to verify: "ask" works in
  desktop app]. Else allow, no output.
- Any error, unknown format, < 3 history runs → allow, reason "no estimate". Never blocks.
- Numbers only: no transcript text in output or logs.
- Parsing: one API call per `message.id` (blocks of one reply repeat it). Usage fields:
  `input_tokens`, `cache_creation.ephemeral_1h_input_tokens` / `ephemeral_5m_input_tokens`,
  `cache_read_input_tokens`, `output_tokens`, `output_tokens_details.thinking_tokens`.

## Tasks

| # | Task | Files | Check | Demo |
|---|---|---|---|---|
| T1 | shared parser + report per turn, plan step, model, subagent | `scripts/transcripts.py`, `scripts/token_report.py`, `scripts/test_transcripts.py`, `scripts/fixtures/`, `CHANGELOG.md` | `python3 -m unittest discover scripts` | run on real session → table |
| T2 | hook: history estimate, threshold, allow on error | `hooks/cost_estimate.py`, `hooks/test_cost_estimate.py` | `python3 -m unittest discover hooks` | pipe sample hook JSON → decision printed |
| T3 | install hook, docs | `settings/settings.json`, `FRAMEWORK.md`, `README.md`, `CHANGELOG.md` | `merge_settings.py` on temp copy: hook added, other keys kept | real session: start subagent → prompt with estimate |

T2 not Ready: 2 `[to verify]` left in Design (hook input field names, "ask" in desktop app). Small real
test first.

Order: T1 → T2 → T3. Fixtures synthetic: no real transcript text (public repo).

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

- LLM estimates: spike → slower, costlier, less accurate.
- Dollars, plan-limit percent: prices not checked.
- Estimates for plain tool calls (~50k units each): rule "give command when cheaper" covers them.
- Live UI panel.

## Constraints

- No LLM call in hook; < 1 s; Python stdlib only.
- Transcript format internal → may change on app update → allow + "no estimate".
- Read only on `~/.claude/projects`.
- Always-loaded rules budget full (24,376 / 24,000 chars if all pending branches merge) → no new
  always-loaded rule text here.
- `install.sh` uses `rsync --delete` → erases installed rules not yet merged. T3 demo: merge settings
  only, until pending branches merged.

## Open questions

| Question | Recommended answer | Decided |
|---|---|---|
| Ask threshold | 200k units ≈ 4 tool calls at 280k context | yes, 2026-12-15 |
| Show estimate below threshold | no, silent | yes, 2026-12-15 |
| Units in prompt | units + "≈ N tool calls here"; no dollars | yes, 2026-12-15 |
| Fork estimate | history median (fork Opus 1,661k) | yes, 2026-12-15 |
| Tool name in older versions (`Task`) | match `Agent` and `Task` | yes, 2026-12-15 |
| GitHub issue for this plan | yes, after plan OK | yes, 2026-12-15 |

## Regression risks

| Risk | Rollback |
|---|---|
| hook slows or blocks every subagent | allow on error; remove hook entry from `~/.claude/settings.json` |
| too many prompts | raise threshold |
| format change → no estimates | allow, "no estimate" |

## Progress

Newest first. One entry per build session: did, check + result, learned, next session should know.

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
