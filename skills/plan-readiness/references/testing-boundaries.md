# Testing Strategy, Boundaries, and Dual-Loop Verification

Make automated verification a first-class deliverable of every plan instead of an afterthought. Separate **inner-loop builder feedback** from **outer-loop independent verification** so coding agents keep fast feedback without becoming the sole judge of their own assumptions.

## 1. Dual-loop ownership model

| Loop | Phase & Owner | Write Boundary | Purpose |
|---|---|---|---|
| **Inner loop** | `Executing` · Builder (`TASK-*`) | Production code + unit / local functional / targeted regression tests | Fast feedback loop while implementing. Single deterministic commands; if a test fails, fix the code — never weaken the test. |
| **Outer loop** | `Verifying` · `independent-test` | **Test files & fixtures ONLY** (never production code) | Clean-context black-box tests derived directly from `intent.md`, `spec.md` (`AC-*`), and `plan.md` to catch shared-assumption blind spots. |
| **Final audit** | `Verifying` · `implementation-check` | **Pure read-only** (no production or test edits) | Independently runs verification commands, inspects test integrity, and audits code + design alignment against `intent.md`, `spec.md`, and `plan.md`. |

## 2. Six-layer test boundary standard

Every master/feature/improvement/bug plan must address all six layers in its **Test Strategy & Boundary Matrix**. When a layer genuinely does not apply, mark it **`Not applicable — [concrete reason]`** rather than silently omitting it or fabricating fake tests.

| Layer | What it proves | Real vs. Mock boundary | Default owner |
|---|---|---|---|
| **Unit** | Pure logic, state transitions, edge/boundary values, invalid inputs, error branches | Isolate external IO, network, and DB with lightweight stubs/fakes | Builder (`TASK-*`, required with code) |
| **Functional** | Business rules (`FR`/`BR`/`SEC`), permissions, idempotency, error recovery | Real domain wiring + lightweight local doubles; **never mock away the core business behavior under test** | Builder (local) + `independent-test` (black-box `AC-*`) |
| **Integration** | Cross-module collaboration, schemas/migrations, API/event contracts, multi-worktree convergence | Real module interactions, temp repos/DBs, or contract verifiers | Integration `TASK` or `independent-test` at `Verifying` |
| **Smoke** | App/CLI/plugin boots cleanly, config/routes/hooks load, critical happy path completes without crashing | Minimal near-real runtime with no core mocking | Integration gate / `independent-test` / `Verifying` |
| **E2E** | User-visible cross-layer workflows directly proving `spec.md` `AC-*` scenarios | Real end-to-end flow; explicitly state real env vs. sandboxed external side effects | `independent-test` / `Verifying` |
| **Regression** *(+ NFR / AI Eval)* | Protects `intent.md` `Must Remain Unchanged` boundaries, performance/security baselines, and LLM/agent evals | Equivalent baseline conditions; bug fixes must reproduce with a failing test before fixing production code | Targeted in `TASK-*`; full suite in `Verifying` |

## 3. Mandatory task-level test contract

Every `TASK-*.md` must specify inside `## Tests and Evals`:
- **`Test files to add/update`**: concrete paths (or `Not applicable — [reason]`), and every new/updated test file must appear inside `Expected write set`.
- **`Test layers & mock boundary`**: which layers this task owns and what must stay real vs. what may be stubbed.
- **`Commands`**: deterministic verification commands (ideally single-command runners exiting non-zero on failure) plus healthy output signals.
- **`Required cases`**: primary, edge, failure, permission/security, and regression scenarios.
- **`Deferred to Verifying (independent-test)`**: explicit handoff of cross-module integration, smoke, E2E, or black-box `AC-*` coverage so nothing falls between parallel tasks.
- **`Pass thresholds`**: observable pass criteria.

## 4. Machine-readable write boundaries

Format `Expected write set` and `Protected files/surfaces` using concrete paths or globs (backticked or comma-separated, e.g. `` `src/auth/*.py`, `tests/test_auth.py` ``) so `check_implementation.py` can deterministically compare `git diff` against the approved plan without guessing from prose.

## 5. UI Visual Feedback Loop contract

Whenever a change touches UI surfaces (`.html`, `.css`, `.scss`, `.jsx`, `.tsx`, `.vue`, `.svelte`, `.astro`, or rendered templates), specify a real visual feedback loop instead of deferring UI checks to manual review by default:

- **Reference baseline**: approved mock path, design spec, or before-screenshot.
- **Viewports & states**: target desktop/mobile viewports (e.g., `1440x900`, `390x844`), themes, and states (default, empty, loading, error, overflow).
- **Inner-loop iteration**: Builder uses an available browser/screenshot tool (Playwright, Chrome DevTools MCP, or built-in browser tool) to iterate `implement → screenshot → compare → adjust` for **2–3 rounds**, saving screenshots locally under `<main-worktree>/docs/plans/<ticket-id>/local/screenshots/<ticket-id>-<state>.png` (resolve via `tickets.py path <ticket-id> --screenshots`; never commit binary screenshots to Git unless golden visual tests are planned).
- **Outer-loop visual check**: `independent-test` (or `lite-verifier`) starts the real app/page, verifies zero console/network errors, captures fresh screenshots, and records results under `### Visual / UI Verification`. Only move visual verification into `What Was NOT Tested` when no browser/screenshot tooling exists in the runtime environment (state the exact missing capability).

## 6. Verification Tiering (`lite` / `standard` / `strict`) and Anti-Downgrade Guardrails

To keep verification thorough without turning `Verifying` into a slow serial bottleneck for trivial work, every approved `plan.md` declares `Verification tier: lite | standard | strict` with a one-line rationale:

| Tier | When appropriate | `Verifying` execution path |
|---|---|---|
| **`lite`** | Routine `fix`/`followup`, or single-module / single-`TASK` low-risk `feature` with no schema/migration, security/tenant, or cross-module contract changes and strong Builder tests | Single clean read-only **`lite-verifier`** skill (`skills/lite-verifier/SKILL.md`): exercises changed flow + **at least 2 nearest neighboring flows**, runs targeted existing tests/lint, completes compact audit + `--expect-fingerprint`, records `verify --stage check --tier lite` (skips `independent-test` unless auto-escalated). |
| **`standard`** *(default `feature`)* | Multi-`TASK` or cross-module features, new external contracts (API/CLI/event/schema), UI flows, or plans assigning outer-loop layers to `independent-test` | Full dual-loop isolation: **`independent-test`** (test-only write boundary, `verify --stage test --tier standard`) → **`implementation-check`** (pure read-only 3-pass audit, reuses fresh `independent-test` execution evidence at the same clean `HEAD`, `verify --stage check --tier standard`). |
| **`strict`** | Auth/permissions/tenant isolation, payments/compliance, irreversible migrations, or changes to `rules/`, `skills/`, `hooks/`, or AI guardrails | Full dual-loop (`standard`) **plus** mandatory Continuous Evals (`run_evals.py`, linked via `--eval-case`), active `pretool_guard.py`, and explicit human line-by-line review of critical-path files. |

**Deterministic Auto-Escalation (`check_implementation.py`):** Even if `plan.md` declares `lite`, `check_implementation.py` sets `verification_tier.escalation_required = true` (forcing upgrade to `standard`) whenever any objective risk signal triggers:
- Any hit on `Protected files/surfaces` or real security/auth/migration/agent-config paths (repo-root `hooks/`, `rules/`, `skills/`, `.claude/`, `.codex/`, `.agents/`, `.github/workflows/`; excludes frontend `src/hooks/`);
- More than **5** non-test files changed or changes spanning **3+** top-level modules;
- Any `unplanned_files`, `deleted_test_files`, or `test_files_with_net_line_loss`;
- A `feature` plan explicitly assigning outer-loop layers to `independent-test`;
- Any rework cycle (`rework_round >= 1`).

## 7. Red-Green Test Lock & Incident-to-Eval Flywheel

- **Bug fixes & rework (`pretool_guard.py`):** Write the failing reproduction test as a new file during Red phase and commit it; existing committed tests in `HEAD` are locked automatically during `fix` `Executing` and `fail-rework` rounds (or strictly locked via `tickets.py test-lock <id> --lock --repro-test <path>`). Human-authorized edits to an existing test require `tickets.py test-lock <id> --unlock --reason "..."`.
- **Permanent Continuous Evals (`continuous-evals`):** After resolving a production incident or significant `fix` Ticket, scaffold a deterministic eval case (`run_evals.py --scaffold-from-ticket <id> --out evals/`) and link it via `tickets.py verify --eval-case evals/<id>.json`.
