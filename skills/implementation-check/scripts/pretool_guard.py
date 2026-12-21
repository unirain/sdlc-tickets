#!/usr/bin/env python3
"""Deterministic PreToolUse write-boundary guardrail for SDLC Tickets.

Reads a Claude Code / Codex PreToolUse JSON payload from stdin and exits 2
(blocking the tool call with an actionable explanation on stderr) when an edit
violates:
  1. Read-only role boundary (`implementation-checker`, `readiness-evaluator`)
  2. Test-only role boundary (`independent-tester`)
  3. Approved Mandate documents (`intent.md`, `spec.md`, `plan.md`) during Executing / Verifying
  4. `Protected files/surfaces` declared in the bound Ticket's approved plan

Zero external dependencies (Python 3.9+ standard library only).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any


WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "edit_file", "write_file"}
BASH_TOOLS = {"Bash", "run_command"}
MUTATING_BASH_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:rm\b|mv\b|cp\b|chmod\b|chown\b|git\s+(?:add|commit|push|reset|checkout|restore|clean|rm|mv|apply|am|rebase|merge)\b|sed\s+-i|perl\s+-i|tee\b|touch\b)"
    r"|(?:>>?)\s*(?!/dev/null\b)(?!\.codex/tickets/reviews/)"
)
REVIEWS_PATH_RE = re.compile(r"(?:^|/)\.codex/tickets/reviews/")


def load_sibling_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {name} from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def strip_dot_slash(raw: str) -> str:
    return re.sub(r"^(?:\./)+", "", raw.replace("\\", "/")).lstrip("/")


def normalize_rel(raw_path: str, repo_root: Path) -> str:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        try:
            return str(candidate.resolve().relative_to(repo_root.resolve())).replace("\\", "/")
        except ValueError:
            return str(candidate.resolve()).replace("\\", "/")
    return strip_dot_slash(raw_path)


def extract_target_paths(tool_input: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for key in ("file_path", "path", "Path", "target_file", "notebook_path"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                val = item.get("file_path") or item.get("path")
                if isinstance(val, str) and val.strip():
                    paths.append(val.strip())
    return paths


def resolve_active_ticket(
    tickets_mod: Any, ctx: Any, session_id: str | None, explicit_ticket: str | None
) -> dict[str, Any] | None:
    tickets, _ = tickets_mod.load_tickets(ctx)
    if explicit_ticket and explicit_ticket in tickets:
        return tickets[explicit_ticket]
    if session_id:
        try:
            key = tickets_mod.session_key(ctx, session_id)
            binding = tickets_mod.load_binding(ctx, key)
            if binding and binding.get("ticket") in tickets:
                return tickets[binding["ticket"]]
        except Exception:
            pass
    matches = tickets_mod.branch_matches(ctx, tickets)
    if len(matches) == 1:
        return tickets[matches[0]]
    return None


def block(reason: str) -> int:
    sys.stderr.write(f"SDLC boundary guard blocked action: {reason}\n")
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", help="Repository/worktree root override")
    parser.add_argument("--state-dir", help="Local state dir override")
    parser.add_argument("--ticket", help="Explicit ticket id override")
    parser.add_argument(
        "--role",
        choices=("builder", "independent-tester", "implementation-checker", "readiness-evaluator"),
        help="Agent role (defaults to SDLC_AGENT_ROLE env var or 'builder')",
    )
    args = parser.parse_args(argv)

    raw = sys.stdin.read(1_000_000)
    try:
        event = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return 0
    if not isinstance(event, dict):
        return 0

    tool_name = str(event.get("tool_name") or "")
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}

    role = (args.role or os.environ.get("SDLC_AGENT_ROLE") or "builder").strip().lower()
    if role not in ("builder", "independent-tester", "implementation-checker", "readiness-evaluator"):
        role = "builder"

    script_dir = Path(__file__).resolve().parent
    check_mod = load_sibling_module("sdlc_check_impl", script_dir / "check_implementation.py")
    tickets_mod = check_mod.load_tickets_module()

    cwd_hint = args.project_root or (event.get("cwd") if isinstance(event.get("cwd"), str) else None)
    ns = argparse.Namespace(project_root=cwd_hint, state_dir=args.state_dir, main_branch=None)
    try:
        ctx = tickets_mod.build_context(ns)
    except Exception:
        return 0
    if not ctx.is_git and not ctx.plans_dir.is_dir():
        return 0

    session_id = event.get("session_id") or event.get("conversationId")
    ticket = resolve_active_ticket(
        tickets_mod, ctx, session_id if isinstance(session_id, str) else None, args.ticket
    )
    planned_tests: list[str] = []
    protected_surfaces: list[str] = []
    mandate_paths: set[str] = set()
    if ticket:
        plan_dir = ctx.plans_dir / ticket["id"]
        contracts = check_mod.collect_plan_contracts(plan_dir, None)
        planned_tests = contracts["planned_test_files"]
        protected_surfaces = contracts["protected_surfaces"]
        for doc in (ticket.get("mandate") or {}).get("docs") or []:
            if doc.get("path"):
                mandate_paths.add(strip_dot_slash(doc["path"]))

    # 1. Read-only roles: block all edits outside .codex/tickets/reviews/ and mutating bash
    if role in ("implementation-checker", "readiness-evaluator"):
        if tool_name in WRITE_TOOLS:
            for raw_path in extract_target_paths(tool_input):
                rel = normalize_rel(raw_path, ctx.root)
                if not REVIEWS_PATH_RE.search(rel):
                    return block(
                        f"role `{role}` is strictly read-only on repository files; "
                        f"cannot modify `{rel}` (only `.codex/tickets/reviews/` reports may be written)."
                    )
        elif tool_name in BASH_TOOLS:
            cmd = str(tool_input.get("command") or tool_input.get("CommandLine") or "")
            if MUTATING_BASH_RE.search(cmd):
                return block(
                    f"role `{role}` cannot run mutating shell command `{cmd.strip()[:120]}`; "
                    "only read-only inspection, verification commands, and `tickets.py verify` are allowed."
                )
        return 0

    # 2. Independent tester: test-only write boundary
    if role == "independent-tester":
        if tool_name in WRITE_TOOLS:
            for raw_path in extract_target_paths(tool_input):
                rel = normalize_rel(raw_path, ctx.root)
                if REVIEWS_PATH_RE.search(rel):
                    continue
                if rel in mandate_paths:
                    return block(
                        f"role `independent-tester` cannot modify approved Mandate doc `{rel}`."
                    )
                if not check_mod.is_test_path(rel, planned_tests):
                    return block(
                        f"role `independent-tester` has a test-only write boundary; "
                        f"cannot modify non-test path `{rel}`. Return defects to Builder instead."
                    )
        return 0

    # 3. Builder: protect approved Mandate docs & plan Protected files/surfaces during Executing/Verifying
    if ticket and ticket.get("phase") in ("Executing", "Verifying") and tool_name in WRITE_TOOLS:
        for raw_path in extract_target_paths(tool_input):
            rel = normalize_rel(raw_path, ctx.root)
            if rel in mandate_paths:
                return block(
                    f"approved Mandate document `{rel}` is locked during `{ticket['phase']}` for ticket "
                    f"`{ticket['id']}`; ask the human and revise through the readiness gate instead of editing silently."
                )
            for pat in protected_surfaces:
                if check_mod.matches_pattern(rel, pat):
                    return block(
                        f"`{rel}` matches Protected surface `{pat}` in ticket `{ticket['id']}`; "
                        "stop and request explicit human approval before touching protected files."
                    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
