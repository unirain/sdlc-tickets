---
name: continuous-evals
description: Build, run, and gate Continuous Evals for agent configuration (CLAUDE.md, AGENTS.md, skills, hooks, subagents, prompts, and model upgrades) and turn resolved fix tickets or production incidents into permanent regression evals. Use when setting up evals/ in a repository, running local or CI eval gates, investigating config/model regressions, or scaffolding an eval case after closing a bug/incident ticket.
---

# Continuous Evals (AI-Native QA Gate)

In an AI-native SDLC, **the configuration that steers agents** (`CLAUDE.md`, `AGENTS.md`, `skills/`, `agents/`, `hooks/`, prompts, and model versions) is production code and must be regression-tested like code. Continuous Evals complement per-Ticket `independent-test` by guarding against silent regressions across configuration changes, skill edits, hook changes, and model upgrades.

## Core principles

1. **Deterministic proof over vibes.** Every eval case MUST include non-empty machine-checkable `checks` (command exit codes, output substrings/exact matches, file assertions, or JSON field checks). Avoid relying solely on LLM-as-judge.
2. **Per-case workspace isolation.** Agent-invoking or mutating cases execute in an isolated temporary `git worktree` (or copied temp dir), preventing cross-case contamination.
3. **Case-level pass rate.** A case passes only when setup succeeds, agent execution (when enabled) exits cleanly, and **every** check passes. Gate CI merges with `--min-pass-rate` (e.g., `0.9` or `1.0`).
4. **Incident → permanent eval flywheel.** Every significant bug fix, security vulnerability, or production incident becomes a permanent eval case in `evals/` (while ad-hoc per-ticket local eval runs/artifacts belong in `<main-worktree>/docs/plans/<ticket-id>/local/evals/`, gitignored via `docs/plans/*/local/`).
5. **Live suite hygiene.** Start with 10 real tasks and grow to 20–50. Retire saturated cases that no longer discriminate as models improve, and continuously add real failure modes.

## Bundled script & templates

- Runner: `scripts/run_evals.py` (Python 3.9+ stdlib only, zero external dependencies).
- Templates under `assets/`:
  - `assets/eval.example.json` — canonical eval case schema (v1)
  - `assets/evals-README.md` — repository `evals/README.md` starter
  - `assets/agent-evals.yml.example` — GitHub Actions CI gate workflow

## Workflows

### 1. Bootstrap `evals/` in a project

1. Create `evals/` at the repository root and copy `assets/evals-README.md` → `evals/README.md` and `assets/eval.example.json` → `evals/01-example.json`.
2. Copy `assets/agent-evals.yml.example` → `.github/workflows/agent-evals.yml` and adjust the path filters (`CLAUDE.md`, `AGENTS.md`, `.claude/**`, `.agents/**`, `skills/**`, `hooks/**`, `evals/**`).
3. Collect 10–20 real recent tasks (then grow to 20–50), each with exact `prompt` (for agent evals) and deterministic `checks`.

### 2. Run evals locally or in CI

```bash
# Validate all evals/*.json (and optional readiness skill rubrics) without running commands
python3 <skills-root>/continuous-evals/scripts/run_evals.py evals/ --validate-only

# Fast zero-API deterministic suite (every PR)
python3 <skills-root>/continuous-evals/scripts/run_evals.py evals/ \
  --mode deterministic --min-pass-rate 1.0 --verbose

# Full suite including agent-in-the-loop cases (config/skill/hook PRs, nightly cron, model upgrades)
AGENT_CLI="claude -p" python3 <skills-root>/continuous-evals/scripts/run_evals.py evals/ \
  --mode full --min-pass-rate 0.9 --record --record-dir evals/results \
  --fail-on-regression evals/results/results.jsonl
```

### 3. Turn a resolved `fix` / incident Ticket into a permanent eval

After a `fix` Ticket or production incident is fixed and verified:

```bash
python3 <skills-root>/continuous-evals/scripts/run_evals.py \
  --scaffold-from-ticket <ticket-id> --out evals/
```

1. Review the generated `evals/<ticket-id>.json`, fill in concrete deterministic `checks` (reproduction test command, lint/guardrail assertions, unchanged-behavior checks), and confirm it passes with `run_evals.py`.
2. Link the eval case on the Ticket verification event if still verifying:
   ```bash
   python3 <skills-root>/manage-tickets/scripts/tickets.py verify <ticket-id> \
     --stage check --verdict pass --eval-case evals/<ticket-id>.json --note "..."
   ```
3. Commit the eval case alongside the fix or as an immediate follow-up commit via `commit-code-changes`.

## Eval case schema (v1)

```json
{
  "schema_version": 1,
  "id": "unique-case-id",
  "name": "Human-readable label",
  "category": "guardrail | incident-regression | skill-behavior | workflow",
  "source_ticket": "optional-ticket-id",
  "added_at": "2026-12-23",
  "isolation": "auto | worktree | copy | inplace",
  "setup": ["optional setup shell command"],
  "prompt": "Optional prompt passed to agent CLI",
  "agent": {
    "cli": "claude -p",
    "timeout_sec": 300
  },
  "checks": [
    {
      "run": "pytest tests/test_target.py -q",
      "expect_exit": 0,
      "contains": ["passed"],
      "not_contains": ["failed", "skipped"]
    },
    {"file_exists": "tests/test_target.py"},
    {"json_check": {"run": "python3 script.py --json", "path": "ok", "equals": true}}
  ]
}
```
