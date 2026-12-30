---
name: lite-verifier
context: fork
description: Fast pure read-only verification for tier=lite changes (routine bug fixes, follow-ups, and low-risk single-module features) entering Verifying. Runs check_implementation.py (auto-escalating to standard dual-loop only when objective high-risk triggers fire), exercises the changed path plus two nearest neighboring flows, runs targeted existing tests/lint, performs a compact audit, and records tickets.py verify --tier lite. Default Verifying path for fix tickets and tier=lite features — skips heavy independent-test unless auto-escalated.
---

# Lite Verifier (Fast Pure Read-Only Verification)

Verify small bug fixes (`fix`), `followup` items, and low-risk single-module `tier=lite` features in a **single fast, clean read-only pass** — without paying the full dual-loop `independent-test` → `implementation-check` overhead, while preserving an objective automatic escalation guardrail whenever risk widens.

## Non-negotiable isolation & speed contract

- **Clean read-only context.** Run via `context: fork` (Claude Code), a fresh read-only subagent (`research` via `invoke_subagent` in Antigravity, or a read-only subagent in Codex), or a clean verification session. NEVER modify production code, test files, configs, or approved planning docs.
- **Skip `independent-test` by default.** Do **NOT** author new outer-loop test suites or run unrelated full-repository E2E suites unless `check_implementation.py` sets `verification_tier.escalation_required == true`.
- **Match the Ticket's language.** Write the report prose, findings, `What Was NOT Checked`, and summary in the **same primary language as the Ticket / docs** (e.g., Chinese Ticket → Chinese report), keeping canonical verdict tokens, severity tags (`[BLOCKER]`, `[IMPORTANT]`, `[NIT]`), IDs, commands, and `sha256` intact.
- **Honest fallback.** If an isolated context is unavailable, mark `Evaluator mode: self-check-fallback (NOT independently verified)` in both the report and `tickets.py verify`.

## Workflow (4 fast steps)

### Step 0: Deterministic pre-check & auto-escalation gate

Run (`<skills-root>` is `.agents/plugins/sdlc-tickets/skills` or `~/.gemini/config/plugins/sdlc-tickets/skills` in Antigravity, `.agents/skills` / `~/.agents/skills` in Codex, or `${CLAUDE_PLUGIN_ROOT}/skills` in Claude Code):

```bash
python3 <skills-root>/implementation-check/scripts/check_implementation.py <ticket-id>
```

1. **Record `git.worktree_fingerprint`** immediately (re-checked in Step 3 to prove zero mutations).
2. **Check `verification_tier.escalation_required`:**
   - If `true` (e.g., touched `Protected files/surfaces`, real security/auth/migration/agent-config surfaces, `>5` non-test files, `>=3` top-level modules, unplanned files, weakened/deleted tests, or `rework_round >= 1`): **STOP immediately and emit `ESCALATE TO STANDARD DUAL-LOOP`** citing `verification_tier.escalation_reasons`, so the main flow routes to [independent-test](../independent-test/SKILL.md) → [implementation-check](../implementation-check/SKILL.md).
   - If `false`: stay on the fast `lite` path below.

### Step 1: Live behavior check + targeted tests

1. **Inspect the actual `git diff`** for the changed files (`git.changed_files`) and any reproduction test added during Red phase (`ticket.test_lock.repro_tests` / `tests.test_files_changed`). Confirm existing assertions were not weakened or deleted.
2. **Run targeted verification commands** (affected module tests, reproduction regression test, and relevant lint/typecheck if fast) — do NOT blindly run unrelated slow E2E suites.
3. **Exercise live behavior:** run the affected CLI/function/app flow **plus at least 2 nearest neighboring flows** to verify the fix/change works in practice and did not break adjacent behavior.
4. **UI check (only when `ui_verification.ui_files_changed` is non-empty):** verify existing local screenshots under `<main-worktree>/docs/plans/<ticket-id>/local/screenshots/` (`screenshots_dir` from `check_implementation.py`, with legacy `.codex/tickets/reviews/screenshots/` fallback) or inspect rendered UI/console errors if browser tooling is available; otherwise explicitly record the missing capability under `What Was NOT Checked`.

### Step 2: Compact 3-pass audit

Check concisely with `file:line` evidence:
1. **Bugs & edge cases:** null/empty/boundary inputs, error handling, unintended side effects, security/permission regressions, and repo `REVIEW.md` rules (if present).
2. **Goal / Mandate alignment:** faithful to Ticket Goal (or approved `intent.md`/`spec.md`/`plan.md` if present), no silent scope creep, no broken `Must Remain Unchanged` behavior.
3. Classify findings as `[BLOCKER]`, `[IMPORTANT]`, or `[NIT]` (**cap `[NIT]` at 5**), and list **`What Was NOT Checked`**.

### Step 3: Prove read-only execution, save report, record verdict

1. Verify zero mutations deterministically:
   ```bash
   python3 <skills-root>/implementation-check/scripts/check_implementation.py <ticket-id> \
     --enforce-role lite-verifier --expect-fingerprint <step0-worktree-fingerprint>
   ```
2. Save a concise local report to `<main-worktree>/docs/plans/<ticket-id>/local/reviews/<ticket-id>-check-<head-sha8>.md` (use `local_reviews.suggested_report_path` or resolve via `tickets.py path <ticket-id> --reviews`; never commit to Git).
3. Record the structured verification verdict in the Ticket ledger:
   ```bash
   python3 <skills-root>/manage-tickets/scripts/tickets.py verify <ticket-id> \
     --stage check \
     --tier lite \
     --verdict pass|pass-with-followups|fail-rework|fail-drift \
     --evaluator-mode isolated-subagent|standalone-session|self-check-fallback \
     --commit <head-sha> \
     --report <local-report-path> \
     [--blocker "<file:line — concrete defect>"] \
     [--drift-item "<goal/mandate drift>"] \
     --note "<one-line summary>" \
     --sync-phase
   ```
4. Present the report verbatim. Do not modify production or test code yourself; return any `fail-rework` blockers to the Builder.
