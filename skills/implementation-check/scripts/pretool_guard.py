#!/usr/bin/env python3
"""Deterministic PreToolUse write-boundary guardrail for SDLC Tickets.

Reads a Claude Code / Codex PreToolUse JSON payload from stdin and exits 2
(blocking the tool call with an actionable explanation on stderr) when an edit
or mutating shell command violates:
  1. Read-only role boundary (`implementation-checker`, `readiness-evaluator`, `lite-verifier`)
  2. Test-only role boundary (`independent-tester`)
  3. Approved Mandate documents (`intent.md`, `spec.md`, `plan.md`) during Executing / Verifying
  4. `Protected files/surfaces` declared in the bound Ticket's approved plan
  5. Test-file lock during `fix` tickets and `fail-rework` rounds (prevents weakening tests;
     human escape hatch via `tickets.py test-lock <id> --unlock --reason "..."`)

Zero external dependencies (Python 3.9+ standard library only).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any


KNOWN_ROLES = (
    "builder",
    "independent-tester",
    "implementation-checker",
    "readiness-evaluator",
    "lite-verifier",
)
READONLY_ROLES = ("implementation-checker", "readiness-evaluator", "lite-verifier")
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "edit_file", "write_file"}
BASH_TOOLS = {"Bash", "run_command"}

# Fast-path shell mutation detectors (intentionally do NOT whitelist paths via regex
# lookaheads so every candidate write target goes through full `..` / symlink resolution).
MUTATING_BASH_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:rm\b|mv\b|cp\b|chmod\b|chown\b|truncate\b|unlink\b|"
    r"git\s+(?:add|commit|push|reset|checkout|restore|clean|rm|mv|apply|am|rebase|merge)\b|"
    r"sed\s+-i|perl\s+-[A-Za-z]*i|tee\b|touch\b)"
    r"|(?:>>?)(?!&[0-9]+\b)\s*(?!/dev/null\b)"
)

DESTRUCTIVE_OR_EDIT_BASH_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:rm\b|mv\b|cp\b|truncate\b|unlink\b|"
    r"git\s+(?:rm|mv|checkout|restore|reset|clean|apply|am)\b|"
    r"sed\s+-i|perl\s+-[A-Za-z]*i|tee\b)"
    r"|(?:>>?)(?!&[0-9]+\b)\s*(?!/dev/null\b)"
)

READONLY_FORBIDDEN_GIT_SUBCOMMANDS = {
    "add",
    "commit",
    "push",
    "reset",
    "checkout",
    "restore",
    "clean",
    "rm",
    "mv",
    "apply",
    "am",
    "rebase",
    "merge",
}
EDITING_GIT_SUBCOMMANDS = {"rm", "mv", "checkout", "restore", "reset", "clean", "apply", "am"}
SHELL_EXPANSION_CHARS = ("$", "`", "*", "?")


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


def resolve_candidate_path(raw_path: str, repo_root: Path) -> Path:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    return (repo_root.resolve() / candidate).resolve()


def normalize_rel(raw_path: str, repo_root: Path, main_root: Path | None = None) -> str:
    """Resolve `.` / `..` / symlinks and return a normalized repo-relative POSIX path when inside the repo."""
    resolved = resolve_candidate_path(raw_path, repo_root)
    roots = [repo_root.resolve()]
    if main_root is not None and main_root.resolve() not in roots:
        roots.append(main_root.resolve())
    for base in roots:
        try:
            rel = resolved.relative_to(base).as_posix()
            return rel if rel else "."
        except ValueError:
            continue
    return resolved.as_posix()


def is_allowed_local_artifact_path(
    raw_path: str,
    repo_root: Path,
    main_root: Path | None = None,
    state_dir: Path | None = None,
) -> bool:
    """True iff `raw_path` resolves (after collapsing `..` and symlinks) strictly inside:
      - `<main-worktree or worktree>/docs/plans/<ticket-id>/local/...`
      - `<state-dir or main-worktree or worktree>/.codex/tickets/reviews/...` (legacy fallback)
    """
    cleaned = raw_path.strip()
    if not cleaned or any(ch in cleaned for ch in ("\x00", "\n", "\r")):
        return False
    resolved = resolve_candidate_path(cleaned, repo_root)

    roots = [repo_root.resolve()]
    if main_root is not None and main_root.resolve() not in roots:
        roots.insert(0, main_root.resolve())

    # 1. Primary per-ticket local artifact dir: docs/plans/<ticket-id>/local/<file...>
    for base in roots:
        try:
            parts = resolved.relative_to(base).parts
        except ValueError:
            continue
        if (
            len(parts) >= 5
            and parts[0] == "docs"
            and parts[1] == "plans"
            and parts[2] not in ("", ".", "..")
            and parts[3] == "local"
        ):
            return True

    # 2. Backward-compatible legacy shared reviews dir: <state-dir>/reviews/<file...>
    review_roots: list[Path] = []
    if state_dir is not None:
        review_roots.append((state_dir / "reviews").resolve())
    for base in roots:
        cand = (base / ".codex" / "tickets" / "reviews").resolve()
        if cand not in review_roots:
            review_roots.append(cand)
    for rev_root in review_roots:
        try:
            parts = resolved.relative_to(rev_root).parts
        except ValueError:
            continue
        if len(parts) >= 1:
            return True

    return False


def strip_heredocs(cmd: str) -> str:
    lines = cmd.splitlines()
    if len(lines) <= 1:
        return cmd
    out: list[str] = []
    end_marker: str | None = None
    for line in lines:
        if end_marker is not None:
            if line.strip() == end_marker:
                end_marker = None
            continue
        out.append(line)
        match = re.search(r"<<[-~]?\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_]+))", line)
        if match:
            end_marker = match.group(1) or match.group(2) or match.group(3)
    return "\n".join(out)


def analyze_bash_mutations(cmd: str, *, readonly_mode: bool) -> tuple[bool, list[str]]:
    """Parse a shell command conservatively into `(parse_ok, mutated_raw_paths)`.

    Returns `parse_ok = False` whenever the command uses unparseable quoting, forbidden git
    mutations (in `readonly_mode`), dynamic shell expansions on write targets, or ambiguous
    in-place flags that cannot be proven safe.
    """
    stripped = strip_heredocs(cmd)
    if any(pat in stripped for pat in ("$(", "`")):
        # Command substitution alongside mutating verbs/redirections cannot be statically trusted in readonly mode.
        if readonly_mode:
            return False, []

    try:
        lexer = shlex.shlex(stripped, posix=True, punctuation_chars=";&|><")
        tokens = list(lexer)
    except ValueError:
        return False, []

    # Split into simple command clauses on ;, &, &&, |, ||
    clauses: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok in (";", "&", "&&", "|", "||"):
            if current:
                clauses.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        clauses.append(current)

    write_targets: list[str] = []

    for clause in clauses:
        # 1. Extract redirections (>, >>, 1>, 2>, &>, etc.) from the clause
        cleaned_clause: list[str] = []
        idx = 0
        while idx < len(clause):
            tok = clause[idx]
            # Operator token `>` or `>>` (optionally preceded by a pure fd token like `1` or `2` or `&`)
            if tok in (">", ">>", "&>", "&>>"):
                if (
                    cleaned_clause
                    and cleaned_clause[-1].isdigit()
                    and tok in (">", ">>")
                ):
                    cleaned_clause.pop()
                if idx + 1 >= len(clause):
                    return False, write_targets
                nxt = clause[idx + 1]
                # Handle `2>&1` / `>&2` tokenized as `>` then `&` then `1` or `&1`
                if nxt == "&" and idx + 2 < len(clause) and clause[idx + 2].isdigit():
                    idx += 3
                    continue
                if nxt.startswith("&") and nxt[1:].isdigit():
                    idx += 2
                    continue
                if nxt != "/dev/null":
                    if any(ch in nxt for ch in SHELL_EXPANSION_CHARS):
                        return False, write_targets + [nxt]
                    write_targets.append(nxt)
                idx += 2
                continue
            # Combined token if any (e.g. `2>/dev/null`)
            redir_match = re.match(r"^(?:[0-9]*|&)>>?(.*)$", tok)
            if redir_match:
                rest = redir_match.group(1)
                if not rest:
                    if idx + 1 >= len(clause):
                        return False, write_targets
                    rest = clause[idx + 1]
                    idx += 2
                else:
                    idx += 1
                if rest.startswith("&") and rest[1:].isdigit():
                    continue
                if rest != "/dev/null":
                    if any(ch in rest for ch in SHELL_EXPANSION_CHARS):
                        return False, write_targets + [rest]
                    write_targets.append(rest)
                continue
            cleaned_clause.append(tok)
            idx += 1

        # 2. Strip leading VAR=val assignments
        while cleaned_clause and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", cleaned_clause[0]):
            cleaned_clause.pop(0)
        if not cleaned_clause:
            continue

        verb = Path(cleaned_clause[0]).name
        args = cleaned_clause[1:]

        if verb == "git":
            # Locate git subcommand (skipping global options like -C <dir>, --git-dir=..., -c k=v)
            g_idx = 0
            sub: str | None = None
            while g_idx < len(args):
                a = args[g_idx]
                if a in ("-C", "-c", "--git-dir", "--work-tree"):
                    g_idx += 2
                    continue
                if a.startswith("-"):
                    g_idx += 1
                    continue
                sub = a
                g_idx += 1
                break
            if sub:
                if readonly_mode and sub in READONLY_FORBIDDEN_GIT_SUBCOMMANDS:
                    return False, write_targets
                if not readonly_mode and sub in EDITING_GIT_SUBCOMMANDS:
                    sub_args = args[g_idx:]
                    paths: list[str] = []
                    after_dd = False
                    for sa in sub_args:
                        if sa == "--":
                            after_dd = True
                            continue
                        if not after_dd and sa.startswith("-"):
                            continue
                        paths.append(sa)
                    if not paths:
                        return False, write_targets + ["."]
                    write_targets.extend(paths)
            continue

        if verb in ("rm", "unlink", "truncate", "tee", "touch"):
            pos = [a for a in args if a != "--" and not a.startswith("-")]
            if not pos:
                return False, write_targets
            if any(any(ch in p for ch in SHELL_EXPANSION_CHARS) for p in pos):
                return False, write_targets + pos
            write_targets.extend(pos)
            continue

        if verb in ("chmod", "chown"):
            pos = []
            after_dd = False
            for a in args:
                if a == "--":
                    after_dd = True
                    continue
                if not after_dd and a.startswith("-"):
                    continue
                pos.append(a)
            # First positional is mode / owner[:group]; remaining are target paths.
            targets = pos[1:]
            if not targets:
                return False, write_targets
            if any(any(ch in p for ch in SHELL_EXPANSION_CHARS) for p in targets):
                return False, write_targets + targets
            write_targets.extend(targets)
            continue

        if verb == "cp":
            if any(a == "-t" or a.startswith("--target-directory") for a in args):
                return False, write_targets
            pos = [a for a in args if a != "--" and not a.startswith("-")]
            if len(pos) < 2:
                return False, write_targets
            dst = pos[-1]
            if any(ch in dst for ch in SHELL_EXPANSION_CHARS):
                return False, write_targets + [dst]
            write_targets.append(dst)
            continue

        if verb == "mv":
            pos = [a for a in args if a != "--" and not a.startswith("-")]
            if len(pos) < 2:
                return False, write_targets
            if any(any(ch in p for ch in SHELL_EXPANSION_CHARS) for p in pos):
                return False, write_targets + pos
            write_targets.extend(pos)
            continue

        if verb in ("sed", "perl"):
            is_inplace = any(
                a == "--in-place"
                or a.startswith("--in-place=")
                or (a.startswith("-") and not a.startswith("--") and "i" in a[1:])
                for a in args
            )
            if is_inplace:
                # Extract target files after -e/-f options or first script argument
                pos = []
                has_explicit_script = False
                a_idx = 0
                while a_idx < len(args):
                    a = args[a_idx]
                    if a in ("-e", "-f"):
                        has_explicit_script = True
                        a_idx += 2
                        continue
                    if a.startswith("-"):
                        a_idx += 1
                        continue
                    pos.append(a)
                    a_idx += 1
                targets = pos if has_explicit_script else pos[1:]
                if not targets:
                    return False, write_targets
                if any(any(ch in p for ch in SHELL_EXPANSION_CHARS) for p in targets):
                    return False, write_targets + targets
                write_targets.extend(targets)
            continue

    return True, write_targets


def normalize_role(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if ":" in cleaned:
        cleaned = cleaned.rsplit(":", 1)[-1]
    cleaned = cleaned.replace("_", "-")
    return cleaned if cleaned in KNOWN_ROLES else None


def resolve_role(args_role: str | None, event: dict[str, Any]) -> str:
    for candidate in (
        args_role,
        os.environ.get("SDLC_AGENT_ROLE"),
        event.get("agent_type"),
        event.get("subagent_type"),
        event.get("agent_name"),
        event.get("role"),
    ):
        role = normalize_role(candidate if isinstance(candidate, str) else None)
        if role:
            return role
    return "builder"


def extract_target_paths(tool_input: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for key in ("file_path", "path", "Path", "target_file", "notebook_path"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())
    edits = tool_input.get("edits") or tool_input.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                val = item.get("file_path") or item.get("path")
                if isinstance(val, str) and val.strip():
                    paths.append(val.strip())
    return paths


def is_tracked_in_head(tickets_mod: Any, ctx: Any, rel: str) -> bool:
    if ctx.is_git:
        res = tickets_mod.git(ctx.root, "cat-file", "-e", f"HEAD:{rel}")
        return res.returncode == 0
    return (ctx.root / rel).exists()


def resolve_active_ticket(
    tickets_mod: Any, ctx: Any, session_id: str | None, explicit_ticket: str | None
) -> dict[str, Any] | None:
    # Fast path: scan only active worktrees first (avoids running git ls-tree across every local branch).
    for include_branches in (False, True):
        tickets, _ = tickets_mod.load_tickets(ctx, include_branches=include_branches)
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
        if not ctx.is_git:
            break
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
        choices=KNOWN_ROLES,
        help="Agent role (defaults to SDLC_AGENT_ROLE, hook event agent_type, or 'builder')",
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
    if tool_name not in WRITE_TOOLS and tool_name not in BASH_TOOLS:
        return 0
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}

    role = resolve_role(args.role, event)

    # Fast path: allow non-mutating Bash commands immediately with zero module imports or git calls.
    if tool_name in BASH_TOOLS:
        cmd = str(tool_input.get("command") or tool_input.get("CommandLine") or "")
        if role in READONLY_ROLES:
            if not MUTATING_BASH_RE.search(cmd):
                return 0
        elif not DESTRUCTIVE_OR_EDIT_BASH_RE.search(cmd):
            return 0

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

    main_root = tickets_mod.main_worktree_root(ctx)

    # 1. Fast path for read-only roles: no ticket/branch scan needed.
    if role in READONLY_ROLES:
        if tool_name in WRITE_TOOLS:
            for raw_path in extract_target_paths(tool_input):
                if not is_allowed_local_artifact_path(raw_path, ctx.root, main_root, ctx.state_dir):
                    rel = normalize_rel(raw_path, ctx.root, main_root)
                    return block(
                        f"role `{role}` is strictly read-only on repository files; "
                        f"cannot modify `{rel}` (only `docs/plans/<ticket-id>/local/` artifacts "
                        f"or legacy `.codex/tickets/reviews/` reports may be written)."
                    )
        elif tool_name in BASH_TOOLS:
            cmd = str(tool_input.get("command") or tool_input.get("CommandLine") or "")
            if MUTATING_BASH_RE.search(cmd):
                parse_ok, targets = analyze_bash_mutations(cmd, readonly_mode=True)
                if not parse_ok or not targets or not all(
                    is_allowed_local_artifact_path(t, ctx.root, main_root, ctx.state_dir) for t in targets
                ):
                    return block(
                        f"role `{role}` cannot run mutating shell command `{cmd.strip()[:120]}`; "
                        "only read-only inspection, verification commands, `tickets.py verify`, and local writes "
                        "under `docs/plans/<ticket-id>/local/` (or legacy `.codex/tickets/reviews/`) are allowed."
                    )
        return 0

    session_id = event.get("session_id") or event.get("conversationId")
    ticket = resolve_active_ticket(
        tickets_mod, ctx, session_id if isinstance(session_id, str) else None, args.ticket
    )
    if role == "builder" and (not ticket or ticket.get("phase") not in ("Executing", "Verifying")):
        return 0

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

    # 2. Independent tester: test-only write boundary (Write tools + destructive Bash targeting non-tests)
    if role == "independent-tester":
        if tool_name in WRITE_TOOLS:
            for raw_path in extract_target_paths(tool_input):
                if is_allowed_local_artifact_path(raw_path, ctx.root, main_root, ctx.state_dir):
                    continue
                rel = normalize_rel(raw_path, ctx.root, main_root)
                if rel in mandate_paths:
                    return block(
                        f"role `independent-tester` cannot modify approved Mandate doc `{rel}`."
                    )
                # Ensure path stays inside the repository/worktree before matching test patterns
                resolved = resolve_candidate_path(raw_path, ctx.root)
                in_repo = False
                for base in (ctx.root.resolve(), main_root.resolve()):
                    try:
                        resolved.relative_to(base)
                        in_repo = True
                        break
                    except ValueError:
                        continue
                if not in_repo or not check_mod.is_test_path(rel, planned_tests):
                    return block(
                        f"role `independent-tester` has a test-only write boundary; "
                        f"cannot modify non-test path `{rel}` (only test files and `docs/plans/<ticket-id>/local/` "
                        "reports/screenshots may be written). Return defects to Builder instead."
                    )
        elif tool_name in BASH_TOOLS:
            cmd = str(tool_input.get("command") or tool_input.get("CommandLine") or "")
            if DESTRUCTIVE_OR_EDIT_BASH_RE.search(cmd):
                parse_ok, targets = analyze_bash_mutations(cmd, readonly_mode=False)
                if not parse_ok:
                    bad_hint = targets[0] if targets else cmd.strip()[:80]
                    return block(
                        f"role `independent-tester` cannot run unsafe mutating Bash `{bad_hint}`; "
                        "only test files and `docs/plans/<ticket-id>/local/` (or legacy `.codex/tickets/reviews/`) "
                        "reports/screenshots may be written."
                    )
                for raw_tok in targets:
                    if is_allowed_local_artifact_path(raw_tok, ctx.root, main_root, ctx.state_dir):
                        continue
                    tok = normalize_rel(raw_tok, ctx.root, main_root)
                    resolved = resolve_candidate_path(raw_tok, ctx.root)
                    in_repo = False
                    for base in (ctx.root.resolve(), main_root.resolve()):
                        try:
                            resolved.relative_to(base)
                            in_repo = True
                            break
                        except ValueError:
                            continue
                    if not in_repo or tok in mandate_paths or not check_mod.is_test_path(tok, planned_tests):
                        return block(
                            f"role `independent-tester` cannot mutate non-test path `{tok}` via Bash; "
                            "only test files and `docs/plans/<ticket-id>/local/` (or legacy `.codex/tickets/reviews/`) "
                            "reports/screenshots may be written."
                        )
        return 0

    # 3. Builder: protect Mandate docs, Protected surfaces, and locked test files during Executing / Verifying
    if ticket and ticket.get("phase") in ("Executing", "Verifying"):
        test_lock = ticket.get("test_lock") or {}
        lock_mode = str(test_lock.get("effective_mode") or "none")

        if tool_name in WRITE_TOOLS:
            for raw_path in extract_target_paths(tool_input):
                if is_allowed_local_artifact_path(raw_path, ctx.root, main_root, ctx.state_dir):
                    continue
                rel = normalize_rel(raw_path, ctx.root, main_root)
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
                if lock_mode in ("strict", "tracked-only") and check_mod.is_test_path(rel, planned_tests):
                    if lock_mode == "strict":
                        return block(
                            f"test-lock (`strict`) is active for ticket `{ticket['id']}`; "
                            f"cannot modify test file `{rel}`. Fix production code instead of altering tests, "
                            f"or ask the human to authorize `tickets.py test-lock {ticket['id']} --unlock --reason \"...\"`."
                        )
                    if is_tracked_in_head(tickets_mod, ctx, rel):
                        return block(
                            f"test-lock (`tracked-only`) is active for ticket `{ticket['id']}` (`{ticket.get('kind')}` / rework); "
                            f"cannot modify existing committed test file `{rel}`. Add a new untracked reproduction test "
                            "during Red phase or fix production code during Green phase; if an existing test truly needs "
                            f"updating, ask the human to run `tickets.py test-lock {ticket['id']} --unlock --reason \"...\"`."
                        )

        elif tool_name in BASH_TOOLS:
            cmd = str(tool_input.get("command") or tool_input.get("CommandLine") or "")
            if DESTRUCTIVE_OR_EDIT_BASH_RE.search(cmd):
                parse_ok, targets = analyze_bash_mutations(cmd, readonly_mode=False)
                if not parse_ok and not targets:
                    targets = ["."]
                for raw_tok in targets:
                    if not any(ch in raw_tok for ch in SHELL_EXPANSION_CHARS) and is_allowed_local_artifact_path(
                        raw_tok, ctx.root, main_root, ctx.state_dir
                    ):
                        continue
                    tok = (
                        raw_tok
                        if any(ch in raw_tok for ch in SHELL_EXPANSION_CHARS)
                        else normalize_rel(raw_tok, ctx.root, main_root)
                    )
                    if tok in mandate_paths or (tok == "." and mandate_paths):
                        return block(
                            f"approved Mandate document `{tok}` cannot be mutated via Bash during `{ticket['phase']}` "
                            f"for ticket `{ticket['id']}`."
                        )
                    for pat in protected_surfaces:
                        if tok == "." or check_mod.matches_pattern(tok, pat):
                            return block(
                                f"`{tok}` matches Protected surface `{pat}` in ticket `{ticket['id']}` and cannot be "
                                "mutated via Bash without explicit human approval."
                            )
                    if lock_mode in ("strict", "tracked-only") and (
                        tok == "." or check_mod.is_test_path(tok, planned_tests) or tok in ("tests", "test")
                    ):
                        if (
                            lock_mode == "strict"
                            or tok in (".", "tests", "test")
                            or tok.endswith("/")
                            or any(ch in tok for ch in SHELL_EXPANSION_CHARS)
                            or is_tracked_in_head(tickets_mod, ctx, tok)
                        ):
                            return block(
                                f"test-lock (`{lock_mode}`) is active for ticket `{ticket['id']}`; "
                                f"cannot mutate test path `{tok}` via Bash. Fix production code instead of altering tests, "
                                f"or ask the human to run `tickets.py test-lock {ticket['id']} --unlock --reason \"...\"`."
                            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
