---
name: independent-test
context: fork
description: Independently audit Builder unit tests and write/execute outer-loop black-box functional, integration, smoke, E2E, and regression tests in a clean context separate from the coding agent. Use ONLY for tier=standard or tier=strict feature verification (or when lite-verifier auto-escalates due to high-risk triggers, or when the user explicitly requests outer-loop independent testing). Do NOT use for routine fix tickets, follow-ups, or tier=lite changes — route those to lite-verifier instead. Strictly limited to writing test files and local reports — never modifies production code or weakens failing assertions.
---

# Independent Outer-Loop Testing

Verify the implementation from a **clean, independent context** separate from the coding agent that wrote the production code. Eliminate shared-assumption bias by deriving black-box tests directly from approved `intent.md`, `spec.md`, and `plan.md`, running the full layered test suite, and handing verified test evidence to `implementation-check`.

## Non-negotiable permission & isolation contract

- **Clean context separate from the Builder.** Run via `context: fork`, an independent `independent-tester` subagent, or a fresh standalone session. Do NOT rely on the coding conversation's explanation of how the implementation works.
- **Test-only write boundary.** You MAY add or edit ONLY test files, test fixtures, and test helper scripts within the repository's test paths (plus save your local test report and UI screenshots under `<main-worktree>/docs/plans/<ticket-id>/local/{reviews,screenshots}/`).
- **STRICTLY FORBIDDEN:**
  - Never modify production code, migrations, schemas, runtime configuration, or approved `intent.md` / `spec.md` / `plan.md`.
  - Never delete, skip, or weaken assertions in existing or newly written tests to make a failing test pass.
  - Never mock away the core business behavior under test.
- **Failing tests are objective defect evidence.** If a valid black-box test fails against the implementation, stop and return `TESTS FAILED — RETURN TO BUILDER` with exact commands and failure outputs so the Builder fixes production code.
- **Honest fallback.** If an isolated context is unavailable, explicitly mark `Evaluator mode: self-check-fallback (NOT independently verified)` in the report.

## When to run (and when NOT to run)

- **`tier=lite` (routine `fix` / `followup` / low-risk single-module `feature`) — DO NOT RUN HERE:** Route directly to pure read-only [lite-verifier](../lite-verifier/SKILL.md) **unless** `check_implementation.py` flags `verification_tier.escalation_required == true` or the user explicitly asks for `independent-test`.
- **`feature` in `Verifying` with `tier=standard` or `tier=strict` (primary trigger):** Run whenever the approved `plan.md` tier is `standard`/`strict` (or auto-escalated from `lite` by `check_implementation.py`), or whenever `plan.md` specifies outer-loop tests (`Functional` black-box `AC-*`, `Integration`, `Smoke`, `E2E`, or full `Regression`).
- **Single high-risk `TASK` (optional):** Run with `--task TASK-NNN` focus to validate a critical contract, permission boundary, or enabler early.
- **Narrow-scope `fix` / escalated mode (only when escalated or explicitly requested on a `fix` without `plan.md`):** Keep scope tightly bounded — confirm the reproduction regression test accurately targets the defect without weakened assertions, test ONLY the **affected module + 2 nearest neighboring regression paths + targeted smoke check**, and run targeted affected test suites (plus full suite only if fast). Do **NOT** invent sprawling multi-layer E2E/Integration suites for unrelated modules.
- **Skip writing new tests** when every applicable test layer already has strong, unmocked coverage on disk — in that case, still audit Builder test integrity, execute the relevant commands yourself, and write the test evidence report.

## Target-language matching

Write the test report prose, findings, `What Was NOT Tested`, and handoff summary in the **same primary language as the Ticket / approved docs** (e.g., Chinese docs → Chinese report), keeping canonical verdict tokens, IDs, file paths, and command outputs verbatim.

## Workflow

1. **Load approved baselines (cold inputs).**
   - Inspect the Ticket via `tickets.py show <ticket-id>` and verify current Mandate docs.
   - Read `docs/plans/<ticket-id>/intent.md`, `spec.md` (especially `FR/BR/DR/IR/SEC/NFR/AI/OBS/AC` and `Must Remain Unchanged`), and `plan.md` + `plans/tasks/*.md` (especially the **Test Strategy & Boundary Matrix** and each task's `## Tests and Evals`).
   - Run `python3 <skills-root>/implementation-check/scripts/check_implementation.py <ticket-id>` to see actual changed files, touched tests, and any deleted/weakened test warnings (`<skills-root>` is `.agents/skills` / `~/.agents/skills` in Codex, `.agents/plugins/sdlc-tickets/skills` in Antigravity, or `${CLAUDE_PLUGIN_ROOT}/skills` in Claude Code).
2. **Audit Builder inner-loop tests first.**
   - Check whether every `TASK`'s `Test files to add/update` was actually created/updated.
   - Inspect changed test files for anti-patterns: happy-path-only coverage, core logic mocked out, assertions removed or loosened (`test_files_with_net_line_loss` / `deleted_test_files`), or brittle coupling to private implementation details.
3. **Design and author outer-loop tests from `intent/spec/plan` (test files only).**
   - Cover every applicable outer-loop layer from `plan.md` (using `Not applicable — [reason]` only where justified):
     - **Black-box Functional (`AC-*`, `FR`, `BR`, `SEC`)**: primary paths, boundary inputs, error/recovery paths, permissions/tenant isolation, idempotency.
     - **Integration / Contract**: cross-module boundaries, schemas/migrations, API/CLI/event contracts, multi-worktree convergence.
     - **Smoke**: clean startup/loading, configuration/routing/hooks, minimal end-to-end critical path with real runtime wiring.
     - **E2E**: user-visible cross-layer workflows directly exercising `AC-*` (note real vs. sandboxed external dependencies).
     - **Regression**: explicit guards for `intent.md` `Must Remain Unchanged` invariants.
   - Keep newly written tests clean, deterministic, and idiomatic to the repository's existing test framework.
4. **Execute the complete layered verification suite (including UI visual feedback loop when UI changed).**
   - Run build, lint/typecheck (if configured), unit, functional, integration, smoke, E2E, and regression commands yourself.
   - If `check_implementation.py` reports non-empty `ui_verification.ui_files_changed` (or `plan.md` specifies UI states), start the app/page using available browser or screenshot tooling (Playwright, Chrome DevTools MCP, or built-in browser tool), verify desktop/mobile viewports and key states (default, empty, loading, error), inspect console/network errors, and save fresh screenshot evidence under `<main-worktree>/docs/plans/<ticket-id>/local/screenshots/<ticket-id>-<state>.png` (resolve via `tickets.py path <ticket-id> --screenshots` or `check_implementation.py`'s `screenshots_dir`; never commit binary screenshots to Git unless golden tests are planned). Only place visual verification in `What Was NOT Tested` when no browser/screenshot capability is available in the environment.
   - Record exact commands, exit codes, and concise observed outputs. Never extrapolate results from unexecuted suites.
5. **Verify test-only write boundary deterministically & record fingerprint.**
   - Before writing the verdict, run:
     ```bash
     python3 <skills-root>/implementation-check/scripts/check_implementation.py <ticket-id> \
       --enforce-role independent-tester --since <pre-test-head-sha>
     ```
   - It must exit `0`, proving that zero production/config/Mandate files were touched and zero existing tests were deleted or suffered net line loss. Record the final `git.worktree_fingerprint` and exact executed command logs in the test report so downstream `implementation-check` can reuse fresh passing test evidence at the same `HEAD` without re-running slow suites unnecessarily.
6. **Write the local test report and record structured ledger feedback.**
   - Resolve `<reviews-dir>` via `tickets.py path <ticket-id> --reviews` (`<main-worktree>/docs/plans/<ticket-id>/local/reviews`) and save the report using [references/test-report-template.md](references/test-report-template.md) to:
     `<reviews-dir>/<ticket-id>-test-<head-sha8>.md`
   - Explicitly document **`What Was NOT Tested`** (missing credentials, external sandbox unavailable, manual-only visual checks, etc.).
   - Record the structured test-stage verdict in the Ticket ledger (so the main flow, `SessionStart` Hook, and board see failures even across compaction or session restarts):
     ```bash
     python3 <skills-root>/manage-tickets/scripts/tickets.py verify <ticket-id> \
       --stage test \
       --verdict pass|fail-rework \
       [--blocker "<test name / file:line — exact defect>"] \
       [--affected-task TASK-NNN] \
       --evaluator-mode isolated-subagent|standalone-session|self-check-fallback \
       --report <local-report-path> \
       --note "<one-line summary>" \
       --sync-phase
     ```
7. **Commit valid new tests (when green) and emit verdict.**
   - If you added/updated test files and the suite passes, keep them clean for atomic commit via `commit-code-changes` (do not commit `docs/plans/<ticket-id>/local/` or `.codex/tickets/`).
   - Emit one of three verdicts:
     - `TESTS READY — HAND OFF TO IMPLEMENTATION-CHECK` (`verify --stage test --verdict pass`): all applicable test layers implemented and passing; proceed directly to pure read-only [implementation-check](../implementation-check/SKILL.md).
     - `TESTS FAILED — RETURN TO BUILDER` (`verify --stage test --verdict fail-rework --blocker ... --sync-phase`): failing tests expose real implementation defects or regressions; return control to the main flow with structured blockers.
     - `BLOCKED — ENVIRONMENT OR SPEC GAP`: required test environment/credentials are unavailable or `spec.md` behavior is ambiguous/contradictory; escalate to the human.

## Calling Orchestrator / Main-Flow Feedback Contract

- When `independent-test` returns `TESTS FAILED` (`next_action: auto-rework`, `rework_round <= 2`), the calling main session automatically enters `Executing`, reads the local report and structured `--blocker` items, fixes production code (never weakening the failing tests), commits atomically, returns to `Verifying`, and launches a **brand-new isolated context** to re-run `independent-test` → `implementation-check`.
- Outer-loop `independent-test` failures share the Ticket's **2-round automatic rework fuse** with `implementation-check`. If `rework_fuse_tripped` is true (`round > 2`, `next_action: escalate-fuse`), **stop automatic rework immediately** (`Blocked`) and present all prior reports verbatim to the human.
