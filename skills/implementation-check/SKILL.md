---
name: implementation-check
context: fork
description: Independently verify a completed implementation in a pure read-only clean context against both empirical code/test evidence and faithfulness to approved intent.md, spec.md, plan.md, and architectural/design decisions (DEC-*). Use in the Verifying phase before integration/Done, or on demand for a single high-risk TASK or fix/followup. Never modifies production or test code; writes detailed audit reports locally under <main-worktree>/docs/plans/<ticket-id>/local/reviews/ and records structured verdicts via tickets.py verify.
---

# Implementation Check (Pure Read-Only Audit)

Audit a completed implementation from a **clean, pure read-only context** separate from the coding agent. Verify **both**:
1. **Empirical code & test integrity** (real command execution, layered test boundary coverage, no weakened tests, no protected-surface violations), and
2. **Alignment with `intent.md`, `spec.md`, `plan.md`, and design intent** (no silent scope creep, no bypassed `DEC-*` architecture decisions, no drifted data flow or failure semantics).

## Non-negotiable isolation & read-only contract

- **Clean context separate from the Builder.** Run via `context: fork`, an independent read-only `implementation-checker` subagent, or a fresh standalone session. Never let the coding agent self-certify its own implementation.
- **Pure read-only on codebase.** NEVER edit production code, test files, migrations, configs, or approved `intent.md` / `spec.md` / `plan.md`. The only permitted writes are:
  1. Saving the detailed audit report locally to `<main-worktree>/docs/plans/<ticket-id>/local/reviews/<ticket-id>-check-<head-sha8>.md` (never into a temporary worktree, never commit to Git), and
  2. Recording the structured verdict event via `tickets.py verify ...` (committed with the ticket ledger).
- **Evidence before opinions.** Treat Agent Execution Reports and chat summaries as unverified claims. Inspect the real git diff, read the changed files, run `check_implementation.py`, and execute verification commands yourself.
- **Honest fallback.** If isolated context is unavailable, explicitly mark `Evaluator mode: self-check-fallback (NOT independently verified)` in both the report and `tickets.py verify --evaluator-mode self-check-fallback`.

## Supported modes & verification tiers

| Mode / Tier | When to use | Anchor baseline |
|---|---|---|
| `full` + `standard` *(default for `feature`)* | `Verifying` gate after `independent-test` | Ticket Mandate + `intent.md` + `spec.md` + `plan.md` + all `TASK-*` + `independent-test` report |
| `full` / `fix` + `lite` (`lite-verifier`) | Low-risk `fix`/`followup` or single-module `feature` with no escalation triggers | Ticket Goal/Mandate + app/CLI live check (+ 2 neighboring flows) + existing tests + compact 3-pass check |
| `full` + `strict` | Auth/tenant/security, payments/compliance, migrations, or `rules/`/`skills/`/`hooks/` changes | Full `standard` + mandatory Continuous Evals (`run_evals.py` / `--eval-case`) + human critical-path line review |
| `task` (`--task TASK-NNN`) | Early drift check after a single high-risk `TASK` | Specific `TASK-NNN` plan + linked Spec IDs + parent architecture/decisions |
| `fix` | Lightweight verification for `fix` tickets or `followup`s | Ticket Goal / Follow-up + regression test + unchanged-behavior boundary + smoke check |

## Run the 3-pass audit

### Step 0: Deterministic pre-check (mandatory first step)

Run the bundled script to gather objective repository and ledger facts (`<skills-root>` is `.agents/skills` / `~/.agents/skills` in Codex, `.agents/plugins/sdlc-tickets/skills` in Antigravity, or `${CLAUDE_PLUGIN_ROOT}/skills` in Claude Code):

```bash
python3 <skills-root>/implementation-check/scripts/check_implementation.py <ticket-id> [--task TASK-NNN] [--mode full|task|fix]
```

Inspect every deterministic flag in the JSON output:
- `git.worktree_fingerprint`: **record this SHA-256 baseline immediately**; in Step 4 you will re-run `check_implementation.py --enforce-role implementation-checker --expect-fingerprint <fp>` to deterministically prove zero codebase mutations even with `Bash` available.
- `rework_context`: check `previous_rework_round`, `max_rework_rounds` (2), and `latest_verification` so you know whether this is a rework re-check and which prior blockers were supposed to be resolved.
- `mandate_doc_drift`: **any modified or missing Mandate doc is an immediate `FAIL — DESIGN/SPEC DRIFT` signal** unless human re-approval was formally recorded.
- `protected_surface_hits`: any touch on `Protected files/surfaces` must be strictly authorized or treated as a `[BLOCKER]`.
- `unplanned_files`: files changed outside `Expected write set` must be explicitly audited as minor tactical adaptations vs. unplanned drift.
- `deleted_test_files` & `test_files_with_net_line_loss`: inspect diffs to confirm no test assertions were silently weakened or deleted.
- `spec_id_inventory` & `plan_id_inventory`: mandatory checklist — every ID must be accounted for in Pass 3.
- `local_dir` / `reviews_dir` / `screenshots_dir`, `local_reviews.existing_reports` & `local_reviews.fresh_independent_test`: `check_implementation.py` resolves `local/` in `<main-worktree>/docs/plans/<ticket-id>/local/` (with backward-compatible fallback scan of `<state-dir>/reviews/` and `screenshots/`) and checks whether `independent-test` already passed for the current clean codebase state (`reusable_evidence == true`). For `effective_tier` in `("standard", "strict")`, if `plan.md` requires outer-loop tests (`Functional` black-box / `Integration` / `Smoke` / `E2E`) that have not been written or run, either require running [independent-test](../independent-test/SKILL.md) first or flag the missing layer as a `[BLOCKER]`.
- `verification_tier`: inspect `declared`, `effective`, `escalation_required`, and `escalation_reasons`. If a `lite` ticket tripped auto-escalation, require full `standard` dual-loop verification before certification.
- `ui_verification`: if `ui_files_changed` is non-empty and `needs_visual_check` is `true`, verify whether UI screenshots/browser checks were executed or explicitly justified under `What Was NOT Checked` due to unavailable tooling.
- `ticket.test_lock`: inspect whether `test-lock` was manually unlocked (`history`) during `fix` or rework and verify every unlocked test change was genuinely human-authorized rather than assertion weakening.
- `review_md_path`: if the repository has a root `REVIEW.md`, read it and enforce its rules alongside the passes below.

### Step 1: Pass 1 — Code & Test Verification (Empirical)

1. Verify test coverage across every applicable layer in `plan.md`'s **Test Strategy & Boundary Matrix** (`Unit`, `Functional`, `Integration`, `Smoke`, `E2E`, `Regression / NFR / AI Eval`).
2. Confirm test integrity: no core business logic mocked away, bug fixes have true regression tests, and no pre-existing assertions were weakened.
3. **Execution evidence (avoid redundant full re-runs):**
   - When `local_reviews.fresh_independent_test.reusable_evidence` is `true` (an isolated `independent-test` run already passed on the exact current clean codebase state and saved its logs on disk), **do NOT blindly re-run slow full build/lint/E2E/UI suites a second time**. Instead, read the `independent-test` report's exact commands, exit codes, and outputs, audit that every required layer is genuinely covered without core-logic mocking, and run only targeted spot-checks for any missing/unclear layer or quick sanity check.
   - When `reusable_evidence` is `false` (no fresh `independent-test` pass, code changed since then, or `task`/`fix` mode), independently execute the relevant build, lint/typecheck, and test commands yourself and record exact exit codes and concise output evidence.

### Step 2: Pass 2 — Bugs & Security

Inspect the full `git diff` and modified files for:
- Logic bugs, missing edge/empty/boundary cases, concurrency/race conditions, broken idempotency, unhandled error/recovery paths, resource leaks.
- Security & compliance: auth/authz checks, tenant isolation, injection/traversal risks, secrets/PII in logs, destructive operations, migration/rollback safety.
- Repository-specific red lines from `REVIEW.md` (if present).

### Step 3: Pass 3 — Intent / Spec / Plan Alignment & Design Integrity

1. **Intent Alignment (`intent.md`)**:
   - Does the actual implementation deliver the `Desired Outcome` and `Success Measures`?
   - **Scope Creep**: did the code add anything listed under `Non-Goals`?
   - **Regression Boundary**: did anything violate `Must Remain Unchanged`?
2. **Spec Requirement Traceability (`spec.md`)**:
   - Account for **every** ID in `spec_id_inventory` (`FR`, `BR`, `DR`, `IR`, `SEC`, `NFR`, `AI`, `OBS`, `AC`) as `Verified`, `Partial`, `Missing`, or `Drifted`, citing exact file/line and test evidence.
3. **Design & Architecture Integrity (anti-drift core)**:
   - **Approved Decisions (`DEC-*`)**: check every `DEC-*` in `spec.md` — was it faithfully implemented, or quietly bypassed/substituted?
   - **Module & Layer Boundaries**: did changes land in the intended architectural layers without cross-layer coupling, unauthorized dependencies, or hidden global state?
   - **Data Flow, State Transitions, and Failure Semantics**: do error handling, retries, compensation, rollback, and HIL controls follow the approved design rationale — not merely a shortcut happy path?
4. **Plan Alignment (`plan.md` & `TASK-*`)**:
   - Check completion of every authorized `TASK` and `GATE`, adherence to `Implementation Strategy`, and classify every deviation (`unplanned_files`, `protected_surface_hits`, implementation differences) into:
     - **Minor Tactical Adaptation** (within Builder authority; no change to architecture, external contract, security posture, or behavior — document transparently),
     - **Implementation Defect / Rework** (bug, missing requirement, missing/failing test, unauthorized protected-file edit), or
     - **Material Design / Spec Drift** (contradicts approved Intent, Spec, `DEC-*`, architecture boundary, or scope — requires human escalation!).

### Step 4: Write local report, record verdict, and escalate cleanly

1. Classify findings strictly as `[BLOCKER]`, `[IMPORTANT]`, or `[NIT]` with concrete `file:line` or section/ID evidence. **Cap `[NIT]` at 5 items** (summarize extras as a count).
2. Explicitly populate **`What Was NOT Checked`** (untested environments, unverified external integrations, skipped E2E due to missing creds, etc.).
3. Choose one of the four explicit verdicts:
   - `PASS — READY FOR HUMAN ACCEPTANCE` (`verify --verdict pass`)
   - `PASS WITH FOLLOW-UPS` (`verify --verdict pass-with-followups` — non-blocking minor items only; open `followup`s for each)
   - `FAIL — REWORK REQUIRED` (`verify --verdict fail-rework` — return to `Executing`; Builder fixes defects/tests, then re-run in a **new** clean context)
   - `FAIL — DESIGN/SPEC DRIFT (ESCALATE TO HUMAN)` (`verify --verdict fail-drift` — **stop**; never let the Builder silently reconcile material drift. Present the human two explicit choices: rework to match approved design, OR formally revise `spec.md`/`plan.md`, re-approve, and refresh `mandate`)
4. Save the full report locally using [references/check-report-template.md](references/check-report-template.md) in the **same primary language as the Ticket / approved docs** (keeping canonical verdict tokens, severity tags, IDs, paths, and `sha256` intact) to `local_reviews.suggested_report_path` (`<main-worktree>/docs/plans/<ticket-id>/local/reviews/<ticket-id>-check-<head-sha8>.md`, or resolve via `tickets.py path <ticket-id> --reviews`; never commit to Git).
5. **Deterministically prove pure read-only execution** before recording the verdict:

```bash
python3 <skills-root>/implementation-check/scripts/check_implementation.py <ticket-id> \
  --enforce-role implementation-checker --expect-fingerprint <step0-worktree-fingerprint>
```

   If it exits non-zero, a codebase file was modified during the audit — do not certify the check; report the boundary violation immediately.
6. Record the structured verification event in the Ticket ledger (always include concrete `--blocker` / `--drift-item` / `--affected-task` flags on failure and pass `--sync-phase` so the Ticket phase and `SessionStart` Hook automatically reflect the feedback loop):

```bash
python3 <skills-root>/manage-tickets/scripts/tickets.py verify <ticket-id> \
  --stage check \
  --tier lite|standard|strict \
  --verdict pass|pass-with-followups|fail-rework|fail-drift \
  --scope full|task|fix [--task TASK-NNN] \
  --evaluator-mode isolated-subagent|standalone-session|self-check-fallback \
  --commit <head-sha> \
  --report <local-report-path> \
  [--eval-case evals/<id>.json] \
  [--blocker "<file:line or ID — concrete fix required>"] \
  [--drift-item "<DEC-NNN / FR-NNN / Mandate — material drift>"] \
  [--affected-task TASK-NNN] \
  --note "<one-line summary>" \
  --sync-phase
```

7. Present the report **verbatim** and frame the final human gate around two crisp questions:
   1. *Is this implementation faithful to the approved Intent, Spec, Plan, and design intent?*
   2. *Are the remaining risks and `What Was NOT Checked` boundaries acceptable?*

## Calling Orchestrator / Main-Flow Feedback & Rework Loop Contract

Read the structured JSON output returned by `tickets.py verify` (or `tickets.py show` / `SessionStart` Hook after compaction/restart):

- **`next_action: "auto-rework"` (`fail-rework`, `rework_round <= 2`)**:
  1. The Ticket transitions back to `Executing` (`--sync-phase`).
  2. The main flow (Builder) automatically reads `<local-report-path>` and every structured `--blocker` / `--affected-task` item.
  3. Fix production code and/or missing tests (never weaken or delete failing assertions), commit atomically via `commit-code-changes`, transition back to `Verifying`, and launch a **brand-new isolated context** (`independent-test` → `implementation-check`).
- **`next_action: "escalate-fuse"` (`fail-rework`, `rework_round > 2`)**:
  - The automatic rework fuse has tripped (`Blocked`). **STOP automatic rework immediately** and present all prior review reports and unresolved blockers verbatim to the human.
- **`next_action: "escalate-drift"` (`fail-drift`)**:
  - **STOP automatic rework immediately** (`Blocked`). Never let the Builder silently reconcile material design/spec drift. Present the verbatim report and structured `--drift-item` list to the human with two explicit choices:
    - **Choice A (Rework code to match approved design):** once the human approves A, return to `Executing`, rework code to restore alignment, commit, and re-run `Verifying` in a fresh context.
    - **Choice B (Revise Spec/Plan):** once the human approves B, return to `Spec` or `Plan`, revise docs, run `readiness-eval`, obtain human re-approval, refresh `mandate` (which resets the rework counter), then re-verify.

## Default PreToolUse Write-Boundary & Test-Lock Guardrail

`scripts/pretool_guard.py` (zero-dependency Python stdlib) is wired by default into Claude Code (`hooks/hooks.json`) and Codex (`codex/hooks.json.template`, opt-out via `install.sh --no-guard`). It resolves the active role automatically from `--role`, `SDLC_AGENT_ROLE`, or the hook event's `agent_type` / `subagent_type` (defaulting to `builder`), and silently passes in non-Git directories or unbound sessions:
- Blocks `Edit`/`Write` and mutating `Bash` for read-only roles (`implementation-checker`, `readiness-evaluator`, `lite-verifier`) outside `docs/plans/<ticket-id>/local/` (and legacy `.codex/tickets/reviews/`), normalizing `..` and symlinks to prevent path traversal escapes.
- Blocks non-test edits and mutating `Bash` on non-test paths (outside `docs/plans/<ticket-id>/local/` and legacy `.codex/tickets/reviews/`) for `independent-tester`.
- Blocks edits and destructive `Bash` targeting approved `Mandate` docs and `Protected files/surfaces` for `builder` during `Executing` / `Verifying`.
- **Enforces Red→Green & Rework Test Lock:** during `fix` `Executing` and `fail-rework` rounds, blocks Builder edits/deletions (including mutating `Bash`) on existing committed tests in `HEAD` (and all test files when `stage == "test"` rework or explicit `tickets.py test-lock <id> --lock` is active), while allowing brand-new untracked reproduction tests during Red phase until committed. Human-authorized edits to an existing test use `tickets.py test-lock <id> --unlock --reason "..."`.
