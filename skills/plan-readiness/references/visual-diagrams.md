# Optional Visual Diagrams for Execution Plans

Visual diagrams help human reviewers verify dependency graphs, critical paths, parallel workstreams (`PG-*`), and phase exit gates (`GATE-*`) in large plans. Diagrams are **optional visual aids** — never a hard requirement and never a substitute for the canonical Markdown tables and IDs (`PHASE-*`, `EN-*`, `EP-*`, `FEAT-*`, `TASK-*`, `GATE-*`, `PG-*`).

## When to generate (and when to skip)

| Plan scope | Tool | Guidance |
|---|---|---|
| `project` master plan or complex `feature` plan with **`> 8` tasks**, multiple phases, or intersecting parallel lanes (`PG-*` / `GATE-*`) | **Archify** (optional, when `/archify` + Node + Chrome are available) | Budget **1–2 diagrams** max: `workflow` (parallel lanes + phase gates + critical path) and/or `tree` (Phase → Enabler/Epic → Feature → Task decomposition). |
| Single-module / `tier=lite` / `bug` / `improvement` plan, or dependency graph with **`≤ 8` nodes** | **Mermaid** (`flowchart LR\|TD`) or existing `Task Map` table | Keep inline in `plan.md`; **omit `%%{init}%%` theme directives** so it follows the reader's theme; no extra title or caption line. |
| Individual `plans/tasks/TASK-NNN-*.md` packets | **Do not generate diagrams** | Task packets are atomic execution contracts for coding agents; link back to `plan.md` or `spec.md` diagrams instead. |

Skip Archify diagrams whenever the plan is small or `/archify` / Chrome is unavailable. Never block the `Plan` gate on diagram tooling.

## Deferred generation workflow (avoid churn and hash drift)

1. **Draft with tables / compact Mermaid first.** During decomposition and Checkpoint 1/2 alignment, use the canonical tables and compact Mermaid so task re-ordering, dependency tweaks, and lane adjustments cost nothing.
2. **Generate once decomposition and lanes converge — BEFORE final cold evaluation.** Once phases, dependencies, parallel groups, and gates stabilize (or on explicit user request), author Archify JSON from the converged `plan.md`:
   - Match the target plan's primary language (`"locale": "zh-CN"` for Chinese plans with Chinese `label` + IDs/terms in `sublabel`; `"locale": "en"` for English plans).
   - Follow the installed Archify skill's `guide --draft <type>` for layout fields (e.g., `lane` and `col` for `workflow`) and default `"quality_profile": "showcase"`.
   - Highlight the critical path, parallel groups (`PG-*`), blocking gates (`GATE-*`), and integration merge points.
3. **Finalize, export, and inspect visually**, then embed the static image into `plan.md`.
4. **Run final `evaluate_plan.py` and independent `readiness-eval` AFTER embedding.** Embedding updates `plan.md` and `bundle_sha256`; running cold evaluation afterwards ensures the evaluated `bundle_sha256` matches the final Human Gate bundle. If Round 1/2 revisions alter task dependencies or lanes, regenerate the affected diagram before re-evaluating.

## Storage and naming contract

Keep large interactive Archify outputs out of Git while versioning the compact embedded image alongside `plan.md`:

| Artifact | Location | Committed? |
|---|---|---|
| Archify working source (`candidate.json`), interactive Viewer `<slug>.html`, and `finalize` receipts | `<main-worktree>/docs/plans/<ticket-id>/local/diagrams/<type>-<slug>-<YYYYMMDD-HHMMSS>/` (resolve base via `tickets.py path <ticket-id> --diagrams`; if no Ticket exists yet, use `.archify/<type>-<slug>-<YYYYMMDD-HHMMSS>/`) | **No** (`docs/plans/*/local/` is gitignored and shared across worktrees) |
| Embedded static diagram | `docs/plans/<ticket-id>/diagrams/plan-<desc>.png` (default; or `.svg` when the repository prefers vector diffs) | **Yes** (committed with `plan.md`) |

**Naming rules:**
- Use descriptive kebab-case prefixed by `plan-`: e.g., `plan-dependency-lanes.png`, `plan-decomposition-tree.png`, `plan-rollout-gates.png`.
- Never use generic names such as `img0.png`, `image1.png`, or `diagram1.png`.

## Color palette, preset, and export

Follow the dual-viewer-friendly visual convention:

- **Default theme (`--theme light`)**: legible on both dark and light GitHub, IDE, and Obsidian themes. Use `--theme dark` only when explicitly requested.
- **Default preset (`--preset editorial`)**: warm off-white paper canvas with restrained brick-red accents — soft and non-glaring even inside dark-mode editors. Optional alternatives:
  - `signal-flow`: cool white with subtle grid, well suited for multi-lane `workflow` plans.
  - `classic`: clean white cards with vivid semantic colors.
  - `blueprint`: cool blue-gray engineering review grid.
- **Default format (`--format png`)**: Viewer-native 4x HD rasterization preserving rounded cards, dot/grid canvas, semantic colors, embedded `JetBrains Mono`, and CJK glyphs consistently across Markdown viewers. Pass `--width 2400` to cap width if desired, or `--format svg` when a repository prefers text-diffable SVG.

```bash
# 1. Resolve shared local/diagrams/ directory in the main worktree
DIAGRAMS_LOCAL="$(python3 <skills-root>/manage-tickets/scripts/tickets.py path <ticket-id> --diagrams)"
WORK_DIR="$DIAGRAMS_LOCAL/<type>-<slug>-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$WORK_DIR"

# 2. Finalize via installed Archify skill (exit code must be 0)
node ~/.agents/skills/archify/bin/archify.mjs finalize <type> \
  "$WORK_DIR/candidate.json" "$WORK_DIR/<slug>.html" --quality showcase

# 3. Export static image with default light + editorial styling into docs/plans/<ticket-id>/diagrams/
bash <skills-root>/manage-tickets/scripts/export_archify_diagram.sh \
  "$WORK_DIR/<slug>.html" "docs/plans/<ticket-id>/diagrams/plan-<desc>.png" \
  --theme light --preset editorial
```

If `finalize` fails, fix the reported diagnostics and re-run (using `--out-dir "$WORK_DIR/review-<n>"` for retries after browser-check). After 2–3 failed repair attempts — or if `/archify`, Node.js, or Chrome is unavailable — fall back cleanly to compact Mermaid (`≤ 8` nodes) or the canonical Markdown tables and note the fallback transparently.

## Mandatory visual check before embedding

Passing `finalize` (`browser-check`) does **not** guarantee visual quality. After exporting the image:

1. Inspect the exported image with the image-reading tool (`read_file` / `Read`) to verify:
   - CJK and Latin glyphs render cleanly with no clipping, truncation, or overflow;
   - label/background contrast, lane headers, and legend are legible;
   - dependency arrows accurately match the `Depends on` column without misdirected crossings;
   - gate boundaries and parallel groups (`PG-*`) contain the exact planned items.
2. If defects appear, adjust `candidate.json`, re-run `finalize`, re-export, and re-inspect.
3. If image inspection is unavailable in the runtime, explicitly disclose `"Visual check skipped"` — never claim the diagram was visually verified.

## Embedding and source-of-truth rules

```markdown
![并行泳道与阶段门禁依赖图：EN-001 完成后解锁 PG-001 两条并行开发线，经 GATE-002 汇合进入集成验收](./diagrams/plan-dependency-lanes.png)
```

- **Alt text IS the caption**: write one descriptive sentence in the plan's language summarizing *what the diagram explains* (never generic `"依赖图"` or `"Dependency graph"`). Do **not** add a separate caption line below the image and do **not** add figure numbers (`图 1`, `Figure 1`).
- **Placement**: insert immediately under `Dependency Graph and Critical Path` (project/improvement/bug plans) or `Task Map and Dependencies` (feature plans).
- **Authoritative contract**: Markdown tables, `Depends on` fields, `Expected write set`, `Protected files/surfaces`, and `Test Strategy and Boundary Matrix` remain the sole normative source of truth — never put dependencies or write boundaries only inside an image.
