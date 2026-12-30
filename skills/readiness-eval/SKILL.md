---
name: readiness-eval
context: fork
description: Independently evaluate an intent.md, spec.md, or plan.md (and child plans) in a clean read-only context before human approval, preventing author self-grading bias. Use before presenting the human approval gate in intent-readiness, spec-readiness, or plan-readiness, or when the user asks to independently audit or re-evaluate a readiness artifact. Never edit the artifact under review and never mark human approval.
---

# Independent Readiness Evaluation

Evaluate a readiness artifact (`intent.md`, `spec.md`, or `plan.md` + `plans/**/*.md`) from a **clean, read-only context** completely separated from the authoring conversation. Eliminate self-grading bias by judging only what is written on disk and verified in the repository.

## Non-negotiable isolation & presentation rules

- **Authors never grade their own drafts.** This evaluation must run in a clean context (`context: fork` in Claude Code, a fresh read-only `research` subagent via `invoke_subagent` in Antigravity, a read-only subagent in Codex, or a separate standalone review session).
- **Cold-packet inputs only.** Read ONLY the inputs defined in [references/cold-packet-contract.md](references/cold-packet-contract.md). Ignore or refuse any author self-score, conversational summary, or oral waiver that is not recorded in the artifact on disk.
- **Match the target artifact's language.** Write all prose, dimension explanations, findings, `What Was NOT Checked`, and recommendation in the **same primary language as the target artifact** (for example, if `plan.md` is written in Chinese, write the evaluation report in Chinese; if English, write in English). Preserve canonical gate verdict tokens (`NOT READY`, `READY FOR HUMAN APPROVAL`, `READY FOR HUMAN REVIEW`), severity tags (`[BLOCKER]`, `[IMPORTANT]`, `[NIT]`), requirement/task IDs, file paths, and `sha256` verbatim.
- **Always show the final score verbatim at the human gate.** The human must always see the exact numeric score, quality band (`Strong` / `Sufficient` / `Below threshold`), threshold, dimension table, and findings before approving.
- **Strictly read-only on project artifacts.** Never edit `intent.md`, `spec.md`, `plan.md`, child plans, production code, or tests. You may only save the review report locally under `<main-worktree>/docs/plans/<ticket-id>/local/reviews/` (never into a temporary worktree, never commit it to Git).
- **Never mark human approval.** Even a `READY FOR HUMAN REVIEW` verdict only authorizes presenting the draft to the human gate.
- **Honest fallback.** If the current runtime cannot run this evaluation in an isolated context, never pretend it was independently verified — explicitly set `Evaluator mode: self-check-fallback (NOT independently verified)` in the report header and recommend re-running in a fresh session.

## Run the evaluation

1. **Validate the cold packet.** Read [references/cold-packet-contract.md](references/cold-packet-contract.md). Identify `stage` (`intent`, `spec`, or `plan`), `work_type` (`project`, `feature`, `improvement`, or `bug`), `round` (`1` or `2`), the target artifact path(s), optional `prior_report_path` (for incremental Round 2), and any required upstream approved artifact(s):
   - `intent`: target `intent.md`
   - `spec`: approved `intent.md` + target `spec.md` (+ parent spec if referenced)
   - `plan`: approved `intent.md` + approved `spec.md` + target `plan.md` & `plans/**/*.md`
2. **Load the authoritative rubric and standard.** Read the matching skill's rubric, standard, and type guide:
   - `intent`: [intent-readiness rubric](../intent-readiness/references/readiness-rubric.md) + type guide (`project.md` / `feature.md` / `improvement.md` / `bug.md`)
   - `spec`: [spec-readiness rubric](../spec-readiness/references/readiness-rubric.md) + [spec-standard.md](../spec-readiness/references/spec-standard.md) + type guide (+ `architecture-decisions.md` / `ai-systems.md` when applicable)
   - `plan`: [plan-readiness rubric](../plan-readiness/references/readiness-rubric.md) + [planning-standard.md](../plan-readiness/references/planning-standard.md) + [testing-boundaries.md](../plan-readiness/references/testing-boundaries.md) + type guide
3. **Run the deterministic structural script first.** Always execute (or re-run) the matching script yourself — never rely solely on a pasted summary (`<skills-root>` is `.agents/skills` / `~/.agents/skills` in Codex, `.agents/plugins/sdlc-tickets/skills` or `~/.gemini/config/plugins/sdlc-tickets/skills` in Antigravity, or `${CLAUDE_PLUGIN_ROOT}/skills` in Claude Code):
   - `intent`: `python3 <skills-root>/intent-readiness/scripts/evaluate_intent.py <intent.md> --type <type>`
   - `spec`: `python3 <skills-root>/spec-readiness/scripts/evaluate_spec.py <spec.md> --type <type>`
   - `plan`: `python3 <skills-root>/plan-readiness/scripts/evaluate_plan.py <planning-root> --type <type>`
   Record the script's exact `artifact_sha256` (or `bundle_sha256` for plans) and any structural failures.
4. **Verify claims against upstream docs and the real repository (read-only).**
   - **Round 1 (full verification):**
     - Check upstream alignment: no silent scope creep, no broken non-goals/invariants, no unapproved architecture or contract overrides, and no missing traceability.
     - For `spec` and `plan`: inspect the actual repository read-only (`rg`, `git rev-parse`, reading referenced files/symbols/commands) to verify claims marked `Observed` or grounded in the codebase. Focus on referenced paths/symbols/commands rather than scanning unrelated directories. Flag invented paths, symbols, commands, revisions, or unverified assumptions.
     - For `plan`: verify the dual-loop test contract (or `tier=lite` scope rationale), dependency acyclicity, non-conflicting write sets, and human checkpoints.
   - **Round 2 (incremental delta verification when `prior_report_path` is provided):**
     - Read the Round 1 report and the artifact diff (`changed_sections` or `git diff`).
     - Re-verify every Round 1 `[BLOCKER]`, every dimension/section touched by edits, and any newly added repo path/symbol claims.
     - Carry forward unchanged, already-verified dimension scores and evidence without re-scanning untouched areas of the repository.
5. **Score honestly with calibrated thresholds.** Apply the stage rubric (0–4 per applicable dimension, linear weighted total `weight × score / 4`). A score of `3` means *Sufficient* (clear and executable without guessing), so all-3s equals `75/100`. Every score and finding must cite exact sections, line numbers, IDs, or repo paths (`Evidence before opinions`).
   - Classify findings strictly as `[BLOCKER]`, `[IMPORTANT]`, or `[NIT]`. Do **not** upgrade stylistic polish or optional enhancements into `[BLOCKER]` just to force another round.
   - **Cap `[NIT]` at 5 items**; summarize any additional nits as a count.
   - Explicitly list **`What Was NOT Checked`** (unverified external docs, inaccessible environments, uninspected repos).
   - Assign quality band alongside the numeric score: `90–100 = Strong`, `threshold–89 = Sufficient`, `< threshold = Below threshold`.
6. **Determine the verdict.**
   - `NOT READY`: structural script failed, score below calibrated threshold (`75` for intent/spec, `80` for plan), any applicable critical dimension `< 3`, missing upstream approval, unresolved `[BLOCKER]`/contradiction, or unverified critical repository claim.
   - `READY FOR HUMAN APPROVAL` (intent) / `READY FOR HUMAN REVIEW` (spec/plan): all deterministic checks pass, score meets threshold (`>= 75` for intent/spec, `>= 80` for plan), all applicable critical dimensions `>= 3`, and zero `[BLOCKER]` items remain. Non-blocking `[IMPORTANT]` and `[NIT]` findings do **not** block presenting the draft + score to the human.
7. **Save the local review report and return verbatim.**
   - When inside a Git repository, determine `<reviews-dir>` via `tickets.py path <ticket-id> --reviews` (`<main-worktree>/docs/plans/<ticket-id>/local/reviews`, using the folder slug as `<ticket-id>` if no Ticket exists yet) and write the full report to `<reviews-dir>/<ticket-id>-<stage>-<sha8>.md`. Never write reports into temporary worktrees or Git-tracked paths.
   - Return the complete report in the target artifact's language following [references/cold-packet-contract.md](references/cold-packet-contract.md).

## Handoff contract for the calling author agent

- Present the returned report — including the **final numeric score, quality band, dimension breakdown, and findings** — **verbatim** at the human gate; never hide scores, soften findings, or omit blockers.
- If `NOT READY`:
  - **Stop and ask the human immediately** if any `[BLOCKER]` requires a product, architecture, capacity, scope, or risk decision — do NOT burn Round 2 guessing or inventing answers.
  - Only invoke Round 2 automatically (maximum **2 automatic rework rounds**, passing `prior_report_path` for fast incremental delta re-check) when the blockers are pure document omissions, formatting, or traceability gaps resolvable from already-approved facts.
  - If Round 2 still fails, stop and present the verbatim report (with final score) and unresolved trade-offs to the human.
- Any material edit to the artifact changes its `sha256` and immediately invalidates the prior evaluation.
