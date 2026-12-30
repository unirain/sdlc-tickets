#!/usr/bin/env python3
"""Deterministic pre-check fact packet generator for implementation-check.

Collects objective facts from the Ticket ledger, approved Mandate documents,
plan write boundaries, git diffs, test-file changes, and Spec/Plan IDs so an
independent read-only checker cannot miss drift, protected-surface edits,
mandate tampering, weakened tests, or unaccounted requirements.

Uses only the Python standard library (Python 3.9+).
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any


SPEC_ID_RE = re.compile(r"\b(FR|BR|DR|IR|SEC|NFR|AI|OBS|AC|DEC)-(\d{3})\b")
PLAN_ID_RE = re.compile(r"\b(PHASE|EN|EP|FEAT|IMPR|BUG|TASK|GATE)-(\d{3})\b")
PATH_TOKEN_RE = re.compile(r"(?:[A-Za-z0-9_.*{}-]+/[A-Za-z0-9_.*{}/-]*|[A-Za-z0-9_.*{}-]+\.[A-Za-z0-9_*]+)")
TEST_PATH_PATTERNS = (
    re.compile(r"(?:^|/)tests?/", re.I),
    re.compile(r"(?:^|/)__tests__/", re.I),
    re.compile(r"(?:^|/)test_[^/]+\.py$", re.I),
    re.compile(r"_test\.[^/]+$", re.I),
    re.compile(r"\.(?:test|spec)\.[^/]+$", re.I),
)
UI_FILE_EXTS = {
    ".html", ".htm", ".css", ".scss", ".sass", ".less",
    ".jsx", ".tsx", ".vue", ".svelte", ".astro",
}
SCREENSHOT_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SENSITIVE_PATH_PATTERNS = (
    # Security, auth, tenancy, permissions, and DB migrations anywhere in the repo
    re.compile(
        r"(?:^|/)(?:auth|security|rbac|tenant|permission|migrations?|alembic)/",
        re.I,
    ),
    # Agent/plugin configuration & CI workflows at repo root or dot-config dirs
    # (intentionally excludes frontend/app hooks like src/hooks/ or app/hooks/)
    re.compile(
        r"^(?:\.(?:claude|claude-plugin|codex|agents|gemini|github/workflows)|hooks|rules|skills)/",
        re.I,
    ),
    re.compile(
        r"(?:^|/)(?:pretool_guard\.py|hooks\.json)$|^(?:\.(?:claude|codex|gemini|vscode)/)?settings\.json$",
        re.I,
    ),
)
VERIFICATION_TIERS = ("lite", "standard", "strict")
LITE_MAX_NON_TEST_FILES = 5
LITE_MAX_TOP_MODULES = 2


def load_tickets_module() -> Any:
    script_path = (
        Path(__file__).resolve().parents[2] / "manage-tickets" / "scripts" / "tickets.py"
    )
    spec = importlib.util.spec_from_file_location("sdlc_tickets_cli", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load tickets.py from {script_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def field_value(text: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}:\s*(.*?)\s*$", text, re.I | re.M)
    return match.group(1).strip() if match else ""


def bullet_value(text: str, name: str) -> str:
    match = re.search(rf"^\s*[-*]\s*{re.escape(name)}:\s*(.*?)\s*$", text, re.I | re.M)
    return match.group(1).strip() if match else ""


def strip_dot_slash(path: str) -> str:
    return re.sub(r"^(?:\./)+", "", path.replace("\\", "/")).lstrip("/")


def extract_path_patterns(raw: str) -> list[str]:
    text = raw.strip()
    if not text:
        return []
    lowered = text.lower()
    if lowered in {"none", "n/a", "-"} or lowered.startswith("none ") or lowered.startswith("not applicable"):
        return []
    candidates = re.findall(r"`([^`]+)`", text)
    if not candidates:
        candidates = [part.strip() for part in re.split(r"[,;\n]+", text) if part.strip()]
    patterns: list[str] = []
    for item in candidates:
        cleaned = strip_dot_slash(re.sub(r"\s+\([^)]*\)\s*$", "", item).strip())
        cleaned = re.sub(r"^(?:new|modified|deleted|updated)\s*:\s*", "", cleaned, flags=re.I)
        if not cleaned or cleaned.lower() in {"none", "n/a"}:
            continue
        if cleaned.startswith("[") and cleaned.endswith("]"):
            continue
        if PATH_TOKEN_RE.search(cleaned):
            # Take the first path-like token if extra trailing words exist
            token = cleaned.split()[0].rstrip(".,;:")
            if token and token not in patterns:
                patterns.append(token)
    return patterns


def matches_pattern(path: str, pattern: str) -> bool:
    norm_path = strip_dot_slash(path)
    norm_pat = strip_dot_slash(pattern)
    if not norm_pat:
        return False
    if norm_pat.endswith("/"):
        return norm_path == norm_pat.rstrip("/") or norm_path.startswith(norm_pat)
    if fnmatch.fnmatch(norm_path, norm_pat):
        return True
    if "**/" in norm_pat:
        simplified = norm_pat.replace("**/", "")
        if fnmatch.fnmatch(norm_path, simplified):
            return True
    if "/" not in norm_pat and "*" not in norm_pat:
        return Path(norm_path).name == norm_pat
    return norm_path.startswith(norm_pat.rstrip("/") + "/")


def is_ticket_local_path(path: str) -> bool:
    norm = strip_dot_slash(path)
    parts = [p for p in norm.split("/") if p]
    return len(parts) >= 4 and parts[0] == "docs" and parts[1] == "plans" and parts[3] == "local"


def is_ledger_or_local_path(path: str, ticket_id: str) -> bool:
    norm = strip_dot_slash(path)
    if norm.startswith(".codex/"):
        return True
    if is_ticket_local_path(norm):
        return True
    if re.fullmatch(r"docs/plans/[^/]+/ticket-events/[^/]+\.json", norm):
        return True
    return False


def is_ticket_plan_doc(path: str, ticket_id: str) -> bool:
    norm = strip_dot_slash(path)
    if is_ticket_local_path(norm):
        return False
    prefix = f"docs/plans/{ticket_id}/"
    return norm.startswith(prefix) and not norm.startswith(prefix + "ticket-events/")


def is_test_path(path: str, planned_tests: list[str]) -> bool:
    norm = strip_dot_slash(path)
    if any(matches_pattern(norm, pat) for pat in planned_tests):
        return True
    return any(regex.search(norm) for regex in TEST_PATH_PATTERNS)


def is_ui_path(path: str) -> bool:
    norm = strip_dot_slash(path)
    return Path(norm).suffix.lower() in UI_FILE_EXTS


def is_sensitive_path(path: str) -> bool:
    norm = strip_dot_slash(path)
    return any(regex.search(norm) for regex in SENSITIVE_PATH_PATTERNS)


def top_module_of(path: str) -> str:
    norm = strip_dot_slash(path)
    parts = [p for p in norm.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("src", "app", "pkg", "lib", "packages", "services", "skills"):
        return f"{parts[0]}/{parts[1]}"
    return parts[0] if parts else norm


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect_plan_contracts(
    plan_dir: Path, task_filter: str | None
) -> dict[str, Any]:
    expected_write_set: list[str] = []
    protected_surfaces: list[str] = []
    planned_test_files: list[str] = []
    planned_commands: list[str] = []
    plan_ids: dict[str, set[str]] = {}
    task_files_inspected: list[str] = []
    declared_tier: str | None = None
    requires_independent_test = False

    def add_unique(target: list[str], items: list[str]) -> None:
        for item in items:
            if item not in target:
                target.append(item)

    if not plan_dir.is_dir():
        return {
            "expected_write_set": expected_write_set,
            "protected_surfaces": protected_surfaces,
            "planned_test_files": planned_test_files,
            "planned_commands": planned_commands,
            "plan_id_inventory": {},
            "task_files_inspected": task_files_inspected,
            "declared_tier": declared_tier,
            "requires_independent_test": requires_independent_test,
        }

    master = plan_dir / "plan.md"
    children = sorted((plan_dir / "plans").rglob("*.md")) if (plan_dir / "plans").is_dir() else []
    all_docs = ([master] if master.is_file() else []) + children

    for doc in all_docs:
        text = doc.read_text(encoding="utf-8", errors="replace")
        if doc == master:
            raw_tier = field_value(text, "Verification tier").lower().split()[0] if field_value(text, "Verification tier") else ""
            if raw_tier in VERIFICATION_TIERS:
                declared_tier = raw_tier
            for line in text.splitlines():
                if "|" in line and "independent-test" in line.lower() and "not applicable" not in line.lower():
                    if not re.search(r"\|\s*layer\s*\|", line, re.I):
                        requires_independent_test = True
                        break
        for prefix, number in PLAN_ID_RE.findall(text):
            plan_ids.setdefault(prefix, set()).add(f"{prefix}-{number}")

        direct_id = field_value(text, "ID")
        is_task = direct_id.startswith("TASK-") or doc.parent.name == "tasks"
        if task_filter and is_task and direct_id != task_filter and task_filter not in doc.name:
            continue
        if is_task:
            task_files_inspected.append(str(doc))

        add_unique(expected_write_set, extract_path_patterns(field_value(text, "Expected write set")))
        add_unique(protected_surfaces, extract_path_patterns(field_value(text, "Protected files/surfaces")))
        add_unique(
            planned_test_files,
            extract_path_patterns(
                bullet_value(text, "Test files to add/update") or bullet_value(text, "Test files")
            ),
        )
        cmd = bullet_value(text, "Commands")
        if cmd and not (cmd.startswith("[") and cmd.endswith("]")):
            if cmd not in planned_commands:
                planned_commands.append(cmd)

        # Also support "## Files that change" bullet sections in plan.md
        files_section = re.search(r"^##\s+Files that change\s*$([\s\S]*?)(?=^##\s+|\Z)", text, re.I | re.M)
        if files_section:
            for line in files_section.group(1).splitlines():
                bullet = re.match(r"^\s*[-*]\s+(.+)$", line)
                if bullet:
                    add_unique(expected_write_set, extract_path_patterns(bullet.group(1)))

    return {
        "expected_write_set": expected_write_set,
        "protected_surfaces": protected_surfaces,
        "planned_test_files": planned_test_files,
        "planned_commands": planned_commands,
        "plan_id_inventory": {k: sorted(v) for k, v in sorted(plan_ids.items())},
        "task_files_inspected": task_files_inspected,
        "declared_tier": declared_tier,
        "requires_independent_test": requires_independent_test,
    }


def collect_spec_ids(spec_path: Path) -> dict[str, list[str]]:
    if not spec_path.is_file():
        return {}
    text = spec_path.read_text(encoding="utf-8", errors="replace")
    found: dict[str, set[str]] = {}
    for prefix, number in SPEC_ID_RE.findall(text):
        found.setdefault(prefix, set()).add(f"{prefix}-{number}")
    return {k: sorted(v) for k, v in sorted(found.items())}


def resolve_base_revision(
    tickets_mod: Any, ctx: Any, ticket: dict[str, Any], explicit_base: str | None, head: str
) -> str | None:
    if not ctx.is_git:
        return None
    if explicit_base:
        rev = tickets_mod.git_out(ctx.root, "rev-parse", "--verify", "--quiet", f"{explicit_base}^{{commit}}")
        if not rev:
            raise ValueError(f"Invalid --base revision: {explicit_base}")
        return rev
    head_commit = tickets_mod.git_out(ctx.root, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}")
    mandate_base = (ticket.get("mandate") or {}).get("base")
    if mandate_base:
        candidate = mandate_base.split("@", 1)[-1] if "@" in mandate_base else mandate_base
        rev = tickets_mod.git_out(ctx.root, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}")
        if rev:
            return rev
    if ctx.branch:
        branch_entry = (ticket.get("branches") or {}).get(ctx.branch) or {}
        branch_base = branch_entry.get("base")
        if branch_base:
            candidate = branch_base.split("@", 1)[-1] if "@" in branch_base else branch_base
            rev = tickets_mod.git_out(ctx.root, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}")
            if rev and (not head_commit or tickets_mod.git(ctx.root, "merge-base", "--is-ancestor", rev, head_commit).returncode == 0):
                return rev
    created_base = ticket.get("created_base")
    if created_base:
        rev = tickets_mod.git_out(ctx.root, "rev-parse", "--verify", "--quiet", f"{created_base}^{{commit}}")
        if rev and head_commit and tickets_mod.git(ctx.root, "merge-base", "--is-ancestor", rev, head_commit).returncode == 0:
            if rev != head_commit:
                return rev
            if head == "HEAD":
                dirty_status = tickets_mod.git_out(ctx.root, "status", "--porcelain=v1") or ""
                if dirty_status.strip():
                    return rev
    merge_base = tickets_mod.git_out(ctx.root, "merge-base", head, ctx.main_branch)
    if merge_base and merge_base != head_commit:
        return merge_base
    parent = tickets_mod.git_out(ctx.root, "rev-parse", "--verify", "--quiet", f"{head}~1^{{commit}}")
    return parent or merge_base


def parse_name_status(raw: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        code = parts[0].strip()
        if code.startswith("R") and len(parts) >= 3:
            items.append(("R", parts[2].strip()))
        elif len(parts) >= 2:
            items.append((code[:1], parts[1].strip()))
    return items


def parse_numstat(raw: str) -> dict[str, tuple[int, int]]:
    stats: dict[str, tuple[int, int]] = {}
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added_s, deleted_s, path = parts[0], parts[1], parts[-1].strip()
        if "=>" in path:
            # Handle rename notation like a/{old => new}.py or old => new
            path = re.sub(r"\{[^{}]*=>\s*([^{}]*)\}", r"\1", path)
            if "=>" in path:
                path = path.split("=>", 1)[1].strip()
        added = int(added_s) if added_s.isdigit() else 0
        deleted = int(deleted_s) if deleted_s.isdigit() else 0
        prev_a, prev_d = stats.get(path, (0, 0))
        stats[path] = (prev_a + added, prev_d + deleted)
    return stats


def collect_git_changes(
    tickets_mod: Any, ctx: Any, base: str | None, head: str
) -> dict[str, Any]:
    if not ctx.is_git:
        return {
            "head_commit": None,
            "base_commit": None,
            "working_tree_dirty": False,
            "changed_files": [],
            "numstat": {},
        }
    head_commit = tickets_mod.git_out(ctx.root, "rev-parse", head)
    committed: list[tuple[str, str]] = []
    numstat: dict[str, tuple[int, int]] = {}

    if base and head_commit and base != head_commit:
        raw_ns = tickets_mod.git_out(ctx.root, "diff", "--name-status", f"{base}..{head}") or ""
        committed = [(s, p) for s, p in parse_name_status(raw_ns) if not is_ticket_local_path(p)]
        raw_num = tickets_mod.git_out(ctx.root, "diff", "--numstat", f"{base}..{head}") or ""
        numstat = {p: counts for p, counts in parse_numstat(raw_num).items() if not is_ticket_local_path(p)}

    uncommitted: list[tuple[str, str]] = []
    dirty = False
    if head == "HEAD":
        staged = [
            (s, p)
            for s, p in parse_name_status(tickets_mod.git_out(ctx.root, "diff", "--cached", "--name-status") or "")
            if not is_ticket_local_path(p)
        ]
        unstaged = [
            (s, p)
            for s, p in parse_name_status(tickets_mod.git_out(ctx.root, "diff", "--name-status") or "")
            if not is_ticket_local_path(p)
        ]
        untracked_raw = tickets_mod.git_out(ctx.root, "ls-files", "--others", "--exclude-standard") or ""
        untracked = [
            ("A", line.strip())
            for line in untracked_raw.splitlines()
            if line.strip() and not is_ticket_local_path(line.strip())
        ]
        uncommitted = staged + unstaged + untracked
        dirty = any(not strip_dot_slash(p).startswith(".codex/") for _, p in uncommitted)

        wt_num = parse_numstat(tickets_mod.git_out(ctx.root, "diff", "--numstat", "HEAD") or "")
        for path, (a, d) in wt_num.items():
            if is_ticket_local_path(path):
                continue
            pa, pd = numstat.get(path, (0, 0))
            numstat[path] = (pa + a, pd + d)
        for _, path in untracked:
            file_path = ctx.root / path
            if file_path.is_file():
                try:
                    lines = len(file_path.read_text(encoding="utf-8", errors="replace").splitlines())
                except OSError:
                    lines = 0
                pa, pd = numstat.get(path, (0, 0))
                numstat[path] = (pa + lines, pd)

    merged: dict[str, dict[str, Any]] = {}
    for status, path in committed:
        merged[path] = {"path": path, "status": status, "sources": ["committed"]}
    for status, path in uncommitted:
        entry = merged.setdefault(path, {"path": path, "status": status, "sources": []})
        entry["status"] = status
        if "uncommitted" not in entry["sources"]:
            entry["sources"].append("uncommitted")

    return {
        "head_commit": head_commit,
        "base_commit": base,
        "working_tree_dirty": dirty,
        "changed_files": [merged[key] for key in sorted(merged)],
        "numstat": numstat,
    }


def compute_worktree_fingerprint(tickets_mod: Any, ctx: Any, ticket_id: str) -> str | None:
    """Deterministic SHA-256 of non-ledger repo state (HEAD + tracked diffs + untracked files).

    Used to prove pure read-only auditors (`implementation-checker`) made zero mutations
    to production code, tests, configs, or approved docs even when Bash is available.
    """
    if not ctx.is_git:
        return None
    h = hashlib.sha256()
    head = tickets_mod.git_out(ctx.root, "rev-parse", "HEAD") or ""
    h.update(f"HEAD:{head}\n".encode("utf-8"))

    status_raw = tickets_mod.git_out(ctx.root, "status", "--porcelain=v1", "--untracked-files=all") or ""
    relevant_entries: list[tuple[str, str]] = []
    for line in status_raw.splitlines():
        if len(line) < 4:
            continue
        code = line[:2]
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip().strip('"')
        if is_ledger_or_local_path(path, ticket_id):
            continue
        relevant_entries.append((code, path))

    for code, path in sorted(relevant_entries):
        h.update(f"STATUS:{code}:{path}\n".encode("utf-8"))
        full = ctx.root / path
        if full.is_file():
            h.update(b"BYTES:")
            h.update(full.read_bytes())
            h.update(b"\n")
        else:
            h.update(b"MISSING\n")
    return h.hexdigest()


def check_role_boundaries(
    tickets_mod: Any,
    ctx: Any,
    ticket_id: str,
    role: str | None,
    since_rev: str | None,
    expect_fingerprint: str | None,
    current_fingerprint: str | None,
    planned_tests: list[str],
) -> dict[str, Any]:
    violations: list[dict[str, str]] = []
    if expect_fingerprint and current_fingerprint != expect_fingerprint:
        violations.append(
            {
                "rule": "readonly-fingerprint-mismatch",
                "detail": (
                    f"Worktree fingerprint changed during read-only audit "
                    f"(expected {expect_fingerprint[:12]}, got {(current_fingerprint or 'none')[:12]})"
                ),
            }
        )
    if role in ("implementation-checker", "lite-verifier") and not expect_fingerprint:
        # Without an explicit baseline fingerprint, assert zero dirty non-ledger files in working tree.
        wt = collect_git_changes(tickets_mod, ctx, None, "HEAD")
        for item in wt["changed_files"]:
            if not is_ledger_or_local_path(item["path"], ticket_id):
                violations.append(
                    {
                        "rule": "readonly-dirty-worktree",
                        "path": item["path"],
                        "detail": f"Uncommitted non-ledger change present during {role} audit: {item['path']}",
                    }
                )
    elif role == "independent-tester":
        delta_base = since_rev or (tickets_mod.git_out(ctx.root, "rev-parse", "HEAD") if ctx.is_git else None)
        delta = collect_git_changes(tickets_mod, ctx, delta_base, "HEAD")
        numstat = delta["numstat"]
        for item in delta["changed_files"]:
            path = item["path"]
            if is_ledger_or_local_path(path, ticket_id):
                continue
            if not is_test_path(path, planned_tests):
                violations.append(
                    {
                        "rule": "test-only-write-boundary",
                        "path": path,
                        "detail": f"independent-tester modified non-test file: {path}",
                    }
                )
            else:
                added, deleted = numstat.get(path, (0, 0))
                if item["status"] == "D":
                    violations.append(
                        {
                            "rule": "deleted-test-file",
                            "path": path,
                            "detail": f"independent-tester deleted test file: {path}",
                        }
                    )
                elif deleted > added:
                    violations.append(
                        {
                            "rule": "weakened-test-net-loss",
                            "path": path,
                            "detail": f"independent-tester caused net line loss (-{deleted}/+{added}) in {path}",
                        }
                    )
    return {
        "role": role,
        "since": since_rev,
        "expected_fingerprint": expect_fingerprint,
        "current_fingerprint": current_fingerprint,
        "ok": not violations,
        "violations": violations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket_id", help="Ticket slug under docs/plans/<ticket-id>")
    parser.add_argument("--project-root", help="Repository/worktree root")
    parser.add_argument("--state-dir", help="Override local shared state directory")
    parser.add_argument("--main-branch", help="Integration branch (default auto-detected)")
    parser.add_argument("--base", help="Base commit/revision for diffing")
    parser.add_argument("--head", default="HEAD", help="Head revision to inspect (default: HEAD)")
    parser.add_argument("--task", help="Focus write-set and plan checks on one TASK-NNN")
    parser.add_argument("--mode", choices=("auto", "full", "task", "fix"), default="auto")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 when deterministic hard flags (mandate drift, protected hits, deleted tests) are present",
    )
    parser.add_argument(
        "--enforce-role",
        choices=("implementation-checker", "independent-tester", "lite-verifier"),
        help="Deterministically enforce role write boundary (exits 1 on violation).",
    )
    parser.add_argument(
        "--expect-fingerprint",
        help="Baseline git.worktree_fingerprint captured before a read-only audit (exits 1 if mutated).",
    )
    parser.add_argument(
        "--since",
        help="Baseline commit SHA before independent-tester started editing tests (defaults to HEAD).",
    )
    args = parser.parse_args(argv)

    tickets_mod = load_tickets_module()
    ns = argparse.Namespace(
        project_root=args.project_root,
        state_dir=args.state_dir,
        main_branch=args.main_branch,
    )
    ctx = tickets_mod.build_context(ns)
    tickets, _ = tickets_mod.load_tickets(ctx)
    ticket = tickets_mod.require_ticket(tickets, args.ticket_id)

    effective_mode = args.mode
    if effective_mode == "auto":
        if args.task:
            effective_mode = "task"
        elif ticket.get("kind") == "fix":
            effective_mode = "fix"
        else:
            effective_mode = "full"

    # 1. Verify Mandate document SHA-256 integrity
    mandate_checks: list[dict[str, Any]] = []
    mandate_drift: list[dict[str, Any]] = []
    mandate = ticket.get("mandate") or {}
    for doc in mandate.get("docs") or []:
        rel_path = doc.get("path", "")
        if is_ticket_local_path(rel_path):
            continue
        expected_sha = doc.get("sha256", "")
        disk_path = ctx.root / rel_path
        if not disk_path.is_file():
            entry = {
                "path": rel_path,
                "expected_sha256": expected_sha,
                "actual_sha256": None,
                "status": "missing",
            }
            mandate_checks.append(entry)
            mandate_drift.append(entry)
        else:
            actual_sha = sha256_file(disk_path)
            status = "matched" if actual_sha == expected_sha else "modified"
            entry = {
                "path": rel_path,
                "expected_sha256": expected_sha,
                "actual_sha256": actual_sha,
                "status": status,
            }
            mandate_checks.append(entry)
            if status != "matched":
                mandate_drift.append(entry)

    # 2. Collect Spec & Plan contracts/inventories
    plan_dir = ctx.plans_dir / ticket["id"]
    intent_path = plan_dir / "intent.md"
    spec_path = plan_dir / "spec.md"
    plan_path = plan_dir / "plan.md"

    spec_ids = collect_spec_ids(spec_path)
    plan_contracts = collect_plan_contracts(plan_dir, args.task)

    # 3. Git diff and boundary checks
    base_rev = resolve_base_revision(tickets_mod, ctx, ticket, args.base, args.head)
    git_info = collect_git_changes(tickets_mod, ctx, base_rev, args.head)
    numstat = git_info["numstat"]

    expected_write_set = plan_contracts["expected_write_set"]
    protected_surfaces = plan_contracts["protected_surfaces"]
    planned_test_files = plan_contracts["planned_test_files"]

    relevant_changes: list[dict[str, Any]] = []
    matched_write_set: list[str] = []
    unplanned_files: list[str] = []
    protected_hits: list[dict[str, str]] = []
    test_files_changed: list[dict[str, Any]] = []
    deleted_test_files: list[str] = []
    test_net_line_loss: list[dict[str, Any]] = []
    ui_files_changed: list[str] = []
    sensitive_files_changed: list[str] = []
    non_test_code_files: list[str] = []

    for item in git_info["changed_files"]:
        path = item["path"]
        if is_ledger_or_local_path(path, ticket["id"]):
            continue
        relevant_changes.append(item)

        for prot in protected_surfaces:
            if matches_pattern(path, prot):
                protected_hits.append({"path": path, "matched_protected": prot})
                break

        if not is_ticket_plan_doc(path, ticket["id"]):
            if expected_write_set:
                if any(matches_pattern(path, pat) for pat in expected_write_set):
                    matched_write_set.append(path)
                else:
                    unplanned_files.append(path)

            if is_test_path(path, planned_test_files):
                added, deleted = numstat.get(path, (0, 0))
                test_entry = {
                    "path": path,
                    "status": item["status"],
                    "added": added,
                    "deleted": deleted,
                }
                test_files_changed.append(test_entry)
                if item["status"] == "D":
                    deleted_test_files.append(path)
                elif deleted > added:
                    test_net_line_loss.append(test_entry)
            else:
                non_test_code_files.append(path)
                if is_ui_path(path):
                    ui_files_changed.append(path)
                if is_sensitive_path(path):
                    sensitive_files_changed.append(path)

    # 4. Local reviews, UI visual evidence & REVIEW.md discovery
    # Primary location: <main-worktree>/docs/plans/<ticket-id>/local/{reviews,screenshots}/
    # Backward-compatible fallback: <state-dir>/reviews/ and <state-dir>/{screenshots,reviews/screenshots}/
    main_root = tickets_mod.main_worktree_root(ctx)
    local_dir = tickets_mod.ticket_local_dir(ctx, ticket["id"])
    reviews_dir = local_dir / "reviews"
    screenshots_dir = local_dir / "screenshots"

    legacy_reviews_dir = ctx.state_dir / "reviews"
    legacy_screenshot_dirs = (
        ctx.state_dir / "screenshots",
        legacy_reviews_dir / "screenshots",
    )

    existing_reviews: list[str] = []
    if reviews_dir.is_dir():
        for p in sorted(reviews_dir.glob("*.md")):
            if p.is_file():
                existing_reviews.append(str(p))
    if legacy_reviews_dir.is_dir():
        for p in sorted(legacy_reviews_dir.glob(f"{ticket['id']}-*.md")):
            if p.is_file() and str(p) not in existing_reviews:
                existing_reviews.append(str(p))

    visual_evidence_files: list[str] = []
    for candidate_ss_dir in (screenshots_dir, reviews_dir / "screenshots"):
        if candidate_ss_dir.is_dir():
            for p in sorted(candidate_ss_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in SCREENSHOT_EXTS and str(p) not in visual_evidence_files:
                    visual_evidence_files.append(str(p))
    for legacy_ss_dir in legacy_screenshot_dirs:
        if legacy_ss_dir.is_dir():
            for p in sorted(legacy_ss_dir.glob(f"{ticket['id']}-*")):
                if p.is_file() and p.suffix.lower() in SCREENSHOT_EXTS and str(p) not in visual_evidence_files:
                    visual_evidence_files.append(str(p))
    needs_visual_check = bool(ui_files_changed) and not bool(visual_evidence_files)

    # 5. Verification tiering & deterministic auto-escalation (anti-downgrade guardrail)
    declared_tier = (
        ticket.get("verification_tier")
        or plan_contracts.get("declared_tier")
        or ("lite" if ticket.get("kind") == "fix" else "standard")
    )
    top_modules = sorted({top_module_of(p) for p in non_test_code_files})
    escalation_reasons: list[str] = []
    if declared_tier == "lite":
        if protected_hits:
            escalation_reasons.append(f"touched Protected files/surfaces ({len(protected_hits)})")
        if sensitive_files_changed:
            escalation_reasons.append(
                f"touched security/migration/agent-config surfaces ({', '.join(sensitive_files_changed[:3])})"
            )
        if len(non_test_code_files) > LITE_MAX_NON_TEST_FILES:
            escalation_reasons.append(
                f"changed {len(non_test_code_files)} non-test files (exceeds lite limit {LITE_MAX_NON_TEST_FILES})"
            )
        if len(top_modules) > LITE_MAX_TOP_MODULES:
            escalation_reasons.append(
                f"changes span {len(top_modules)} top-level modules ({', '.join(top_modules[:4])})"
            )
        if unplanned_files:
            escalation_reasons.append(
                f"changed {len(unplanned_files)} unplanned file(s) outside Expected write set"
            )
        if deleted_test_files or test_net_line_loss:
            escalation_reasons.append("deleted or weakened existing test assertions")
        if ticket.get("kind") == "feature" and plan_contracts.get("requires_independent_test"):
            escalation_reasons.append("plan.md assigns outer-loop test layers to independent-test")
        if int(ticket.get("rework_round") or 0) >= 1:
            escalation_reasons.append("rework round >= 1 requires full dual-loop verification")

    effective_tier = "standard" if (declared_tier == "lite" and escalation_reasons) else declared_tier
    tier_escalation_required = bool(escalation_reasons)

    head_short = (git_info["head_commit"] or "working")[:8]
    suggested_report = str(reviews_dir / f"{ticket['id']}-check-{head_short}.md")
    review_md = ctx.root / "REVIEW.md"
    worktree_fp = compute_worktree_fingerprint(tickets_mod, ctx, ticket["id"])
    role_check = check_role_boundaries(
        tickets_mod,
        ctx,
        ticket["id"],
        args.enforce_role,
        args.since,
        args.expect_fingerprint,
        worktree_fp,
        planned_test_files,
    )

    # Detect whether a fresh passing independent-test report already exists at the current clean codebase state,
    # allowing implementation-check to reuse its execution evidence without re-running slow suites twice.
    fresh_test_event: dict[str, Any] | None = None
    for item in reversed(ticket.get("verifications") or []):
        if (item.get("stage") or "check") == "test" and item.get("scope") != "task":
            if item.get("verdict") in ("pass", "pass-with-followups"):
                fresh_test_event = item
            break
    fresh_test_commit = (fresh_test_event or {}).get("commit") or ""
    fresh_test_report = (fresh_test_event or {}).get("report") or ""
    fresh_test_report_exists = False
    if fresh_test_report:
        rp = Path(fresh_test_report).expanduser()
        if rp.is_absolute():
            candidates = [rp]
        else:
            candidates = [
                ctx.root / rp,
                main_root / rp,
                ctx.state_dir.parent.parent / rp,
            ]
        fresh_test_report_exists = any(c.is_file() for c in candidates)
    has_uncommitted_code = any(
        "uncommitted" in item.get("sources", []) for item in relevant_changes
    )
    fresh_test_reusable = False
    if fresh_test_event and fresh_test_report_exists and not has_uncommitted_code:
        if not ctx.is_git:
            fresh_test_reusable = True
        elif fresh_test_commit and git_info["head_commit"]:
            verified_full = tickets_mod.git_out(
                ctx.root, "rev-parse", "--verify", "--quiet", f"{fresh_test_commit}^{{commit}}"
            )
            if verified_full and (
                verified_full == git_info["head_commit"]
                or (
                    tickets_mod.git(ctx.root, "merge-base", "--is-ancestor", verified_full, git_info["head_commit"]).returncode == 0
                    and tickets_mod.git_non_event_change_after(ctx, verified_full, git_info["head_commit"]) is None
                )
            ):
                fresh_test_reusable = True
    fresh_independent_test = {
        "available": bool(fresh_test_event),
        "commit": fresh_test_commit or None,
        "report": fresh_test_report or None,
        "report_exists": fresh_test_report_exists,
        "reusable_evidence": fresh_test_reusable,
    }

    hard_flags: list[str] = []
    if mandate_drift:
        hard_flags.append(f"mandate_doc_drift ({len(mandate_drift)} doc(s))")
    if protected_hits:
        hard_flags.append(f"protected_surface_hits ({len(protected_hits)} file(s))")
    if deleted_test_files:
        hard_flags.append(f"deleted_test_files ({len(deleted_test_files)} file(s))")
    if not role_check["ok"]:
        hard_flags.append(f"role_boundary_violations ({len(role_check['violations'])})")

    payload = {
        "ticket": {
            "id": ticket["id"],
            "kind": ticket["kind"],
            "phase": ticket["phase"],
            "title": ticket["title"],
            "task_done": ticket["task_done"],
            "task_total": ticket["task_total"],
            "open_followups": ticket["open_followups"],
            "active_branches": ticket["active_branches"],
            "verification_status": ticket.get("verification_status"),
            "verification_tier": declared_tier,
            "eval_cases": ticket.get("eval_cases") or [],
            "test_lock": ticket.get("test_lock"),
            "rework_round": ticket.get("rework_round", 0),
            "max_rework_rounds": ticket.get("max_rework_rounds", 2),
            "rework_fuse_tripped": ticket.get("rework_fuse_tripped", False),
        },
        "verification_tier": {
            "declared": declared_tier,
            "effective": effective_tier,
            "escalation_required": tier_escalation_required,
            "escalation_reasons": escalation_reasons,
            "non_test_code_files_count": len(non_test_code_files),
            "top_modules": top_modules,
            "sensitive_files_changed": sensitive_files_changed,
        },
        "ui_verification": {
            "ui_files_changed": ui_files_changed,
            "visual_evidence_files": visual_evidence_files,
            "needs_visual_check": needs_visual_check,
            "screenshots_dir": str(screenshots_dir),
        },
        "rework_context": {
            "previous_rework_round": ticket.get("rework_round", 0),
            "max_rework_rounds": ticket.get("max_rework_rounds", 2),
            "rework_fuse_tripped": ticket.get("rework_fuse_tripped", False),
            "latest_verification": ticket.get("latest_verification"),
            "verification_feedback": ticket.get("verification_feedback"),
        },
        "mode": effective_mode,
        "task_filter": args.task,
        "git": {
            "base_commit": git_info["base_commit"],
            "head_commit": git_info["head_commit"],
            "working_tree_dirty": git_info["working_tree_dirty"],
            "worktree_fingerprint": worktree_fp,
            "changed_file_count": len(relevant_changes),
            "changed_files": relevant_changes,
        },
        "artifacts": {
            "intent_md": str(intent_path) if intent_path.is_file() else None,
            "spec_md": str(spec_path) if spec_path.is_file() else None,
            "plan_md": str(plan_path) if plan_path.is_file() else None,
            "review_md": str(review_md) if review_md.is_file() else None,
            "task_files_inspected": plan_contracts["task_files_inspected"],
        },
        "mandate_doc_checks": mandate_checks,
        "mandate_doc_drift": mandate_drift,
        "boundaries": {
            "expected_write_set": expected_write_set,
            "protected_surfaces": protected_surfaces,
            "matched_write_set": matched_write_set,
            "unplanned_files": unplanned_files,
            "protected_surface_hits": protected_hits,
        },
        "role_boundary_check": role_check,
        "tests": {
            "planned_test_files": planned_test_files,
            "planned_commands": plan_contracts["planned_commands"],
            "test_files_changed": test_files_changed,
            "deleted_test_files": deleted_test_files,
            "test_files_with_net_line_loss": test_net_line_loss,
        },
        "spec_id_inventory": spec_ids,
        "plan_id_inventory": plan_contracts["plan_id_inventory"],
        "local_dir": str(local_dir),
        "reviews_dir": str(reviews_dir),
        "screenshots_dir": str(screenshots_dir),
        "local_reviews": {
            "local_dir": str(local_dir),
            "reviews_dir": str(reviews_dir),
            "screenshots_dir": str(screenshots_dir),
            "existing_reports": existing_reviews,
            "suggested_report_path": suggested_report,
            "fresh_independent_test": fresh_independent_test,
        },
        "hard_flags": hard_flags,
        "has_hard_flags": bool(hard_flags),
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    if (args.enforce_role or args.expect_fingerprint) and not role_check["ok"]:
        return 1
    if args.strict and hard_flags:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
