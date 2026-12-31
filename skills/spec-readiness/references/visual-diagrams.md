# Optional Visual Diagrams for Specifications

Visual diagrams help human reviewers inspect architecture boundaries, call chains, state machines, and data models at the `Spec` gate. Diagrams are **optional visual aids** — never a hard requirement and never a substitute for normative Markdown text, tables, or stable IDs (`FR-*`, `DEC-*`, `AC-*`).

## When to generate (and when to skip)

Choose the lightest representation that removes ambiguity; do not default to the heaviest tool:

| Content shape | Tool | Guidance |
|---|---|---|
| Multi-component architecture, trust boundaries, cross-service sequence, dataflow pipeline, stateful lifecycle/recovery, or ERD (`> 8` nodes or non-trivial boundaries) | **Archify** (optional, when `/archify` + Node + Chrome are available) | Budget **1–3 diagrams** per complex `project` or `feature` spec. |
| Simple workflow, sequence, or state machine (**`≤ 8` nodes**) | **Mermaid** (`flowchart LR\|TD`, `sequenceDiagram`, `stateDiagram-v2`) | Keep inline in `spec.md`; **omit `%%{init}%%` theme directives** so it follows the reader's theme; no extra title or caption line. |
| Comparisons, matrices, permission tables, or numeric budgets | **Markdown table** | Clearer than a diagram; do not draw decorative figures. |

Skip Archify diagrams for simple single-module specs, lightweight `bug` / `improvement` specs where text/tables are already clear, or environments without `/archify` / Chrome. Never block the `Spec` gate on diagram tooling.

## Deferred generation workflow (avoid churn and hash drift)

1. **Draft with text / compact Mermaid first.** During adaptive interview rounds, iterate using prose, tables, and (if helpful) compact Mermaid blocks. Do not render Archify diagrams while core decisions are still shifting.
2. **Generate once prose converges — BEFORE final cold evaluation.** When the specification is ready for `readiness-eval` (or when the user explicitly requests diagrams), author Archify JSON directly from the converged `spec.md` sections (or converged Mermaid topology):
   - Match the target spec's primary language (e.g., `"locale": "zh-CN"` with Chinese `label` and concise English technical terms in `sublabel`; `"locale": "en"` for English specs).
   - Follow the installed Archify skill's `guide --draft <type>` for layout fields (e.g., `grid` `row`/`col` for `architecture`, `lane`/`col` for `workflow`) and default `"quality_profile": "showcase"` (`"standard"` allowed for dense ERDs).
   - Put key guards, failure/recovery paths, trust boundaries, and outcomes on canvas.
3. **Finalize, export, and inspect visually**, then embed the static image into `spec.md`.
4. **Run final `evaluate_spec.py` and independent `readiness-eval` AFTER embedding.** Because embedding changes `spec.md` and updates `artifact_sha256`, running cold evaluation after embedding guarantees that the evaluated `sha256` matches the final Human Gate version. If Round 1/2 revisions change diagram topology, regenerate the affected diagram before re-evaluating; pure wording edits that do not change topology do not require re-rendering.

## Storage and naming contract

Keep large interactive Archify outputs out of Git while versioning the compact embedded image alongside `spec.md`:

| Artifact | Location | Committed? |
|---|---|---|
| Archify working source (`candidate.json`), interactive Viewer `<slug>.html`, and `finalize` receipts | `<main-worktree>/docs/plans/<ticket-id>/local/diagrams/<type>-<slug>-<YYYYMMDD-HHMMSS>/` (resolve base via `tickets.py path <ticket-id> --diagrams`; if no Ticket exists yet, use `.archify/<type>-<slug>-<YYYYMMDD-HHMMSS>/`) | **No** (`docs/plans/*/local/` is gitignored and shared across worktrees) |
| Embedded static diagram | `docs/plans/<ticket-id>/diagrams/spec-<desc>.png` (default; or `.svg` when the repository prefers vector diffs) | **Yes** (committed with `spec.md`) |

**Naming rules:**
- Use descriptive kebab-case prefixed by `spec-`: e.g., `spec-architecture.png`, `spec-auth-sequence.png`, `spec-order-lifecycle.png`, `spec-data-erd.png`.
- Never use generic names such as `img0.png`, `image1.png`, or `diagram1.png`.

## Color palette, preset, and export

Follow the dual-viewer-friendly visual convention:

- **Default theme (`--theme light`)**: legible on both dark and light GitHub, IDE, and Obsidian themes. Use `--theme dark` only when explicitly requested.
- **Default preset (`--preset editorial`)**: warm off-white paper canvas with restrained brick-red accents — soft and non-glaring even inside dark-mode editors. Optional alternatives:
  - `classic`: clean white cards with vivid semantic colors.
  - `signal-flow`: cool white with subtle grid, well suited for `sequence` and `workflow`.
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
  "$WORK_DIR/<slug>.html" "docs/plans/<ticket-id>/diagrams/spec-<desc>.png" \
  --theme light --preset editorial
```

If `finalize` fails, fix the reported diagnostics and re-run (using `--out-dir "$WORK_DIR/review-<n>"` for retries after browser-check). After 2–3 failed repair attempts — or if `/archify`, Node.js, or Chrome is unavailable — fall back cleanly to compact Mermaid (`≤ 8` nodes) or structured tables and note the fallback transparently.

## Mandatory visual check before embedding

Passing `finalize` (`browser-check`) does **not** guarantee visual quality. After exporting the image:

1. Inspect the exported image with the image-reading tool (`read_file` / `Read`) to verify:
   - CJK and Latin glyphs render cleanly with no clipping, truncation, or overflow;
   - label/background contrast and legend readability are clear;
   - arrows connect cleanly without obscuring nodes or misstating direction;
   - trust/region/group containers enclose the right components.
2. If defects appear, adjust `candidate.json`, re-run `finalize`, re-export, and re-inspect.
3. If image inspection is unavailable in the runtime, explicitly disclose `"Visual check skipped"` — never claim the diagram was visually verified.

## Embedding and source-of-truth rules

```markdown
![系统架构与租户隔离边界：网关完成鉴权后按租户路由至隔离数据面，失败请求进入死信队列](./diagrams/spec-architecture.png)
```

- **Alt text IS the caption**: write one descriptive sentence in the spec's language summarizing *what the diagram explains* (never generic `"架构图"` or `"Diagram"`). Do **not** add a separate caption line below the image and do **not** add figure numbers (`图 1`, `Figure 1`).
- **Placement**: insert immediately after the introductory paragraph of the relevant section (`Architecture Overview`, `Architecture and Technology Impact`, `Workflows, States, Errors, and Recovery`, `Data and Storage Architecture`, etc.).
- **Authoritative contract**: Markdown prose, tables, and stable IDs (`FR-*`, `BR-*`, `DR-*`, `IR-*`, `SEC-*`, `DEC-*`, `AC-*`) remain the sole normative source of truth so cold `readiness-eval` and downstream agents never miss requirements hidden inside an image.
