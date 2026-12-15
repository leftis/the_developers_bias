# 001 Cost estimate before expensive agent actions

Issue: none yet (needs owner's yes) · Track: Planned · Status: Shaping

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
| T1 | shared parser + report per turn, plan step, model, subagent | `scripts/transcripts.py`, `scripts/token_report.py`, `scripts/test_transcripts.py`, `scripts/fixtures/*.jsonl` | `python3 -m unittest discover scripts` | run on real session → table |
| T2 | hook: history estimate, threshold, allow on error | `hooks/cost_estimate.py`, `hooks/test_cost_estimate.py` | `python3 -m unittest discover hooks` | pipe sample hook JSON → decision printed |
| T3 | install hook, docs | `settings/settings.json`, `FRAMEWORK.md`, `README.md`, `CHANGELOG.md` | `merge_settings.py` on temp copy: hook added, other keys kept | real session: start subagent → prompt with estimate |

Order: T1 → T2 → T3. Fixtures synthetic: no real transcript text (public repo).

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
| Ask threshold | 200k units ≈ 4 tool calls at 280k context | |
| Show estimate below threshold | no, silent | |
| Units in prompt | units + "≈ N tool calls here"; no dollars | |
| Fork estimate | history median (fork Opus 1,661k) | |
| Tool name in older versions (`Task`) | match `Agent` and `Task` | |
| GitHub issue for this plan | yes, after plan OK | |

## Regression risks

| Risk | Rollback |
|---|---|
| hook slows or blocks every subagent | allow on error; remove hook entry from `~/.claude/settings.json` |
| too many prompts | raise threshold |
| format change → no estimates | allow, "no estimate" |
