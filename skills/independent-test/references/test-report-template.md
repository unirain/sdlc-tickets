# Independent Test Report Template

Save locally to `<main-worktree>/docs/plans/<ticket-id>/local/reviews/<ticket-id>-test-<head-sha8>.md` (never commit to Git). Write prose and headings in the same primary language as the Ticket / approved docs while keeping canonical verdict tokens, IDs, paths, and commands intact.

```markdown
## Independent Test Report

- Ticket: `<ticket-id>`
- Scope: full | task (`TASK-NNN`) | fix (narrow-scope)
- Head commit: `<full-sha>` (dirty: yes/no)
- Worktree fingerprint: `<64-hex sha256 from check_implementation.py>`
- Evaluator mode: isolated-subagent | standalone-session | self-check-fallback (NOT independently verified)
- Verdict: TESTS READY — HAND OFF TO IMPLEMENTATION-CHECK | TESTS FAILED — RETURN TO BUILDER | BLOCKED — ENVIRONMENT OR SPEC GAP

### Builder Test Audit
- Planned task test files present: Yes / No (`<list missing>`)
- Weakened or deleted existing assertions: None / `<file:line details>`
- Improper core-logic mocking detected: None / `<file:line details>`

### Outer-Loop Tests Added / Updated (Test-Only Write Boundary)
- `<test file path>` — `<layer: Functional/Integration/Smoke/E2E/Regression>` — verifies `<FR/AC/invariant IDs>`

### Layered Execution Evidence
| Layer | Status | Command | Exit | Observed Result / Summary |
|---|---|---|---:|---|
| Build / Lint | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |
| Unit | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |
| Functional | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |
| Integration | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |
| Smoke | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |
| E2E | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |
| Regression / NFR / AI Eval | PASS / FAIL / N/A | `<cmd>` | `0` | `<concise output>` |

### Visual / UI Verification
- Applicable: Yes | Not applicable — `<reason, e.g. no UI files changed>`
- Tooling used: `<Playwright / Chrome DevTools MCP / Browser tool / Unavailable (explain)>`
- Viewports & states checked: `<e.g. 1440x900, 390x844; default, empty, error>`
- Console / network errors: None | `<exact errors>`
- Screenshot evidence paths: `<docs/plans/<ticket-id>/local/screenshots/... or none>`
- Visual discrepancies: None | `<description>`

### Failures & Defects Found (if any)
- `[FAIL]` `<test name / file:line>` — verifies `<spec ID or invariant>` — `<exact error and reproduction command>`

### What Was NOT Tested
- `<Explicit blind spots, unavailable environments/credentials, or justified N/A layers>`

### Handoff Next Step
<Proceed to `implementation-check`, or exact production fixes required from Builder without weakening tests.>
```
