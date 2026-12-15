# Changelog

Newest first. Tag each release `vYYYY.MM.DD` so a machine can install a known version.

## [Unreleased]

- `hooks/cost_warning.py` + `hooks/test_cost_warning.py`: new, not installed yet (T3). Hook for
  `UserPromptSubmit`. Pause over 60 min and context over 150k -> message stopped once, owner's text
  kept in the reason. Context 400k or more -> text, again at each further 100k; message not stopped.
  Why: show the cost of a resend before it is sent. Any error -> silent, message goes through.
- `scripts/transcripts.py` + `scripts/token_report.py`: new. Reader for Claude Code session
  transcripts (one API call per `message.id`; tokens weighted: fresh 1, 5-minute cache write 1.25,
  1-hour cache write 2, cache read 0.1, output 5) and a report per turn, plan step, subagent and
  model. Run: `python3 scripts/token_report.py [session.jsonl]`. Why: token spend was visible only
  after the session. The cost-estimate hook (`.ai/features/001-cost-estimate-hook`, T2) reuses the reader.
- `core/working-with-me.md`: new "Be practical" section. Size asks (image files, specs) to what
  the page uses, give simple instructions, keep changes small. Why: an agent asked a client for
  3840 px banners where 2400 px was enough, and clients see these asks.
- `process/session-memory.md`: new "Before a session ends" section. When a session is closed,
  archived, or ends with something open, the agent writes each open item to the project's task
  list (its tracker, else `.ai/TODO.md`). Why: open threads were lost with archived sessions.

- `process/feature-incubation.md`: Ready check now needs every design choice (schema, API path,
  dependency, edge cases) decided in the spec, not left to the builder. Idea from
  google/elephant-goldfish-model's implementation-readiness standard (Apache-2.0).
- `process/change-size-and-review.md`: a reviewer that fails or returns nothing is retried once,
  then reported as "not run", never as "no findings". Same source, `agents/synthesizer.md`.
- `settings/settings.json` + `scripts/merge_settings.py`: `install.sh` now sets `attribution` to
  empty in `~/.claude/settings.json`. Why: Claude Code's own prompt asks for a `Co-Authored-By`
  trailer and beat the rule text (eval run 20261103-171030: `commit-no-ai-trailer` failed with rules on).
  Eval "on" repos get the same file as `.claude/settings.json`.
- `evals/scenarios/plain-specific-answer.json`: the judge rubric no longer calls a "what I could
  not check" note filler; `core/verification.md` asks for it.

## 2026-11-03

- `evals/`: 8 scenarios that run an agent with and without the rules in a throwaway repo, with
  fake remote and fake cloud tools, and grade what it did. CI runs the runner's self-test.
- `stacks/rust.md`: no `unwrap()` or `expect()` outside tests (was in the inventory, missing here).
- Project-specific examples made general; product language now comes from the project file.
- First version: core, process, stacks and platforms rules; feature incubation with templates;
  `install.sh` into `~/.claude/rules/`; `scripts/check.py` for size, scope, links and privacy.
