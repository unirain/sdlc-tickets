# Cold-Packet Contract for Independent Readiness Evaluation

This contract governs how `intent-readiness`, `spec-readiness`, and `plan-readiness` hand off a draft to an independent clean-context evaluator (`readiness-eval` / `readiness-evaluator`), preventing self-grading bias and prompt contamination.

## 1. Allowed vs. Forbidden Inputs

### Allowed (the Cold Packet)
Pass ONLY structured pointers and deterministic outputs:
- `stage`: `intent` | `spec` | `plan`
- `work_type`: `project` | `feature` | `improvement` | `bug`
- `ticket_id`: Ticket slug (if bound)
- `round`: `1` or `2` (max 2 automatic rounds)
- `target_path`: Path to `intent.md`, `spec.md`, or planning root (`docs/plans/<id>/`)
- `upstream_paths`: Approved upstream docs (`intent.md` when evaluating `spec`; `intent.md` + `spec.md` when evaluating `plan`; parent spec/architecture if referenced)
- `script_output`: Raw JSON output from `evaluate_intent.py`, `evaluate_spec.py`, or `evaluate_plan.py` (the evaluator re-runs the script to verify freshness and `sha256`)
- `prior_report_path` *(Round 2 only, optional)*: Path to the Round 1 local report under `<main-worktree>/docs/plans/<ticket-id>/local/reviews/` (plus optional list of `changed_sections` or `git diff` of the artifact) so Round 2 runs a fast incremental delta re-check on prior `[BLOCKER]` items and modified sections instead of rescanning untouched parts of the codebase.

### Strictly Forbidden
Never pass any of the following into the evaluator prompt:
- Interview or drafting conversation history
- Author's self-assigned score or readiness opinion ("I think this scores 88")
- Oral explanations, justifications, or waivers not written into the artifact on disk
- Instructions to "be lenient", "approve quickly", or "ignore section X because the user mentioned it in chat"

> **Why this matters:** Any decision or accepted risk that exists only in chat will be invisible to downstream coding agents and reviewers. If the cold evaluator flags it, write it into the document's `Accepted Risks`, `Non-Goals`, `Deferred`, or `Decision Register` instead of briefing the evaluator out-of-band.

## 2. Evaluator Modes & Honest Fallback

| Mode | When to use |
|---|---|
| `isolated-subagent` | Invoked via a clean read-only subagent (`invoke_subagent` with `research` in Antigravity, `readiness-evaluator` / `context: fork` in Claude Code, read-only subagent in Codex) |
| `standalone-session` | Invoked directly by the user in a fresh session (including cross-model review) |
| `self-check-fallback` | ONLY when the runtime cannot spawn an isolated context; must be labeled `self-check-fallback (NOT independently verified)` and never presented as an independent pass |

## 3. Target-Language Matching

- **Match the primary language of the target artifact.** If `intent.md`, `spec.md`, or `plan.md` is written in Chinese, write the entire report (section headings, dimension names, evidence explanations, findings, `What Was NOT Checked`, recommendation) in Chinese. If written in English, write in English.
- **Keep canonical tokens intact** for consistency and machine scanning: verdict tokens (`NOT READY`, `READY FOR HUMAN APPROVAL`, `READY FOR HUMAN REVIEW`), severity tags (`[BLOCKER]`, `[IMPORTANT]`, `[NIT]`), quality bands (`Strong` / `Sufficient` / `Below threshold`), artifact IDs (`FR-001`, `TASK-001`, etc.), paths, and `sha256`.

## 4. Local Report Storage

Save detailed reports to the Ticket's shared `local/reviews/` directory in the main worktree (resolved via `tickets.py path <ticket-id> --reviews`; never commit to Git):

```text
<main-worktree>/docs/plans/<ticket-id>/local/reviews/<ticket-id>-<stage>-<sha8>.md
```

- `<stage>` is `intent`, `spec`, or `plan`.
- `<sha8>` is the first 8 hex characters of `artifact_sha256` (or `bundle_sha256` for `plan`).
- If the repository has no Ticket yet, use the parent folder slug or filename stem as `<ticket-id>`.

## 5. Standardized Report Format

Return this structure in the **target artifact's primary language** (the author agent must present it — including the final numeric score and quality band — **verbatim** at the human gate):

```markdown
## Independent Readiness Evaluation (<stage>)  <!-- localize heading to target artifact language, e.g. 独立就绪度评审 (plan) -->

- Ticket: <ticket-id or none>
- Artifact: `<path>` (sha256: `<sha256>`)
- Upstream baseline: `<paths or none>`
- Evaluator mode: isolated-subagent | standalone-session | self-check-fallback (NOT independently verified)
- Review round: <1/2 | 2/2 (incremental) | manual>
- Deterministic script: PASS | FAIL (coverage: <N>%, issues: <summary>)
- Semantic score: <0-100> / 100 (<Strong | Sufficient | Below threshold> · threshold: <75|80>)
- Verdict: NOT READY | READY FOR HUMAN APPROVAL | READY FOR HUMAN REVIEW
- Local report: `<path to docs/plans/<ticket-id>/local/reviews/...>`

### Dimension Scores
| Dimension | Weight | Score (0-4) | Critical | Evidence / Citation |
|---|---:|---:|:---:|---|
| ... | ... | ... | ... | `<section/line/ID/repo path>` |

### Findings (by severity)
- [BLOCKER] `<file:line or section>` — <what is wrong, why it blocks, concrete fix>
- [IMPORTANT] `<file:line or section>` — <material risk or gap>
- [NIT] `<file:line or section>` — <minor polish> (max 5 nits; if more: `+N additional nits omitted`)

### Contradictions & Unverified Claims
- <Contradictions with upstream approved docs or real repository state, or None>

### What Was NOT Checked
- <Explicit list of unverified external sources, environments, or surfaces>

### Recommendation
<One concise sentence stating next action for author or human gate.>
```

## 6. Calibrated Thresholds, Rework Loop & Invalidation Rules

1. **Calibrated thresholds (matching `3 = Sufficient`):**
   - `intent` / `spec`: `>= 75/100`, all applicable critical dimensions `>= 3/4`, zero `[BLOCKER]` items, deterministic script passes.
   - `plan`: `>= 80/100`, all applicable critical dimensions `>= 3/4`, zero `[BLOCKER]` items, deterministic script passes.
   - Quality bands shown to the human: `90–100 = Strong`, `threshold–89 = Sufficient`, `< threshold = Below threshold`.
2. **Do not loop on non-blockers or human decisions:** If zero `[BLOCKER]` items remain and thresholds are met, emit `READY FOR HUMAN APPROVAL` / `READY FOR HUMAN REVIEW` immediately so the human reviews the draft + final score. If a `[BLOCKER]` requires a product, architecture, capacity, scope, or risk choice, stop immediately and ask the human instead of inventing answers to pass evaluation.
3. **Incremental Round 2 (max 2 automatic rounds):** Only when Round 1 returns `NOT READY` due to pure document omissions, structure, or traceability gaps, update the draft and launch a **new** clean context for Round 2 passing `prior_report_path` so Round 2 verifies only prior blockers + modified sections + fresh script/hash instead of rescanning untouched repo files.
4. **Round 2 fuse:** If Round 2 still returns `NOT READY`, stop iterating and present the verbatim report (including final score) plus unresolved trade-offs to the human.
5. **Hash invalidation:** Any material edit to the target artifact changes its `sha256` and immediately invalidates earlier evaluation reports.
