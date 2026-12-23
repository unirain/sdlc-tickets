#!/usr/bin/env python3
"""Continuous Evals runner for AI-native SDLC configuration and incident regressions.

Supports:
  - Pure deterministic evals (`--mode deterministic` / `--no-agent`, $0 API cost)
  - Full agent-in-the-loop evals (`--mode full`, using `AGENT_CLI` or `agent.cli`)
  - Per-case workspace isolation (`git worktree`, temp copy, or `inplace`)
  - Case-level pass-rate gating (`--min-pass-rate`), trend recording (`--record`),
    and regression detection (`--fail-on-regression`)
  - Schema validation across `evals/*.json` and readiness rubrics (`--validate-only`)
  - Scaffolding permanent evals from resolved Tickets (`--scaffold-from-ticket`)

Zero external dependencies (Python 3.9+ standard library only).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import glob
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any


VALID_ISOLATIONS = ("auto", "worktree", "copy", "inplace")
VALID_MODES = ("auto", "deterministic", "full")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def git_out(cwd: Path, *args: str) -> str | None:
    res = subprocess.run(
        ["git", *args], cwd=cwd, text=True, capture_output=True, check=False
    )
    return res.stdout.strip() if res.returncode == 0 else None


def is_git_repo(path: Path) -> bool:
    return git_out(path, "rev-parse", "--is-inside-work-tree") == "true"


def validate_case(data: Any, source_name: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return [f"{source_name}: eval file must contain a JSON object"]
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        errors.append(f"{source_name}: missing non-empty 'checks' list")
    else:
        for idx, chk in enumerate(checks):
            if isinstance(chk, str):
                if not chk.strip():
                    errors.append(f"{source_name}: checks[{idx}] is an empty command string")
            elif isinstance(chk, dict):
                has_kind = any(
                    k in chk for k in ("run", "file_exists", "file_not_exists", "json_check")
                )
                if not has_kind:
                    errors.append(
                        f"{source_name}: checks[{idx}] must define 'run', 'file_exists', 'file_not_exists', or 'json_check'"
                    )
                if "json_check" in chk:
                    jc = chk["json_check"]
                    if not isinstance(jc, dict) or not jc.get("run") or "path" not in jc:
                        errors.append(
                            f"{source_name}: checks[{idx}].json_check requires 'run' and 'path'"
                        )
            else:
                errors.append(f"{source_name}: checks[{idx}] must be string or object")
    isolation = data.get("isolation", "auto")
    if isolation not in VALID_ISOLATIONS:
        errors.append(f"{source_name}: invalid isolation {isolation!r}")
    setup = data.get("setup", [])
    if setup is not None and (not isinstance(setup, list) or not all(isinstance(s, str) for s in setup)):
        errors.append(f"{source_name}: 'setup' must be a list of command strings")
    agent = data.get("agent")
    if agent is not None:
        if not isinstance(agent, dict):
            errors.append(f"{source_name}: 'agent' must be an object")
        elif not isinstance(data.get("prompt"), str) or not data["prompt"].strip():
            errors.append(f"{source_name}: eval with 'agent' must include a non-empty 'prompt'")
    return errors


def validate_rubric_file(path: Path) -> list[str]:
    errors: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{path}: invalid JSON ({exc})"]
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list) or not data["cases"]:
        return [f"{path}: rubric file must contain a non-empty 'cases' list"]
    seen_ids: set[str] = set()
    for idx, case in enumerate(data["cases"]):
        if not isinstance(case, dict):
            errors.append(f"{path}: cases[{idx}] must be an object")
            continue
        cid = case.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"{path}: cases[{idx}] missing non-empty 'id'")
        elif cid in seen_ids:
            errors.append(f"{path}: duplicate case id {cid!r}")
        else:
            seen_ids.add(cid)
        if not isinstance(case.get("prompt"), str) or not case["prompt"].strip():
            errors.append(f"{path}: case {cid or idx} missing non-empty 'prompt'")
        if not isinstance(case.get("must"), list) or not case["must"]:
            errors.append(f"{path}: case {cid or idx} missing non-empty 'must' list")
        if not isinstance(case.get("must_not"), list) or not case["must_not"]:
            errors.append(f"{path}: case {cid or idx} missing non-empty 'must_not' list")
    return errors


def load_evals(evals_path: Path, name_filter: str | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    if evals_path.is_file():
        files = [evals_path]
    elif evals_path.is_dir():
        files = sorted(evals_path.glob("*.json"))
    else:
        return [], [f"eval path not found: {evals_path}"]

    cases: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{path.name}: invalid JSON ({exc})")
            continue
        file_errors = validate_case(data, path.name)
        if file_errors:
            errors.extend(file_errors)
            continue
        case_id = str(data.get("id") or path.stem)
        if case_id in seen_ids:
            errors.append(f"{path.name}: duplicate eval id {case_id!r}")
            continue
        seen_ids.add(case_id)
        data["id"] = case_id
        data.setdefault("name", case_id)
        data.setdefault("isolation", "auto")
        data["_file"] = str(path)
        if name_filter and name_filter.lower() not in case_id.lower() and name_filter.lower() not in str(data["name"]).lower():
            continue
        cases.append(data)
    return cases, errors


def traverse_json_path(obj: Any, dotted: str) -> tuple[bool, Any]:
    if not dotted:
        return True, obj
    current = obj
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def run_single_check(check: dict[str, Any] | str, workdir: Path, extra_env: dict[str, str]) -> dict[str, Any]:
    env = {**os.environ, **extra_env}
    if isinstance(check, str):
        check_obj: dict[str, Any] = {"run": check, "expect_exit": 0}
    else:
        check_obj = check

    if "file_exists" in check_obj:
        rel = str(check_obj["file_exists"])
        exists = (workdir / rel).exists()
        return {
            "label": f"file_exists:{rel}",
            "passed": exists,
            "detail": "ok" if exists else f"missing file {rel}",
        }

    if "file_not_exists" in check_obj:
        rel = str(check_obj["file_not_exists"])
        exists = (workdir / rel).exists()
        return {
            "label": f"file_not_exists:{rel}",
            "passed": not exists,
            "detail": "ok" if not exists else f"unexpected file exists {rel}",
        }

    if "json_check" in check_obj:
        jc = check_obj["json_check"]
        cmd = str(jc["run"])
        timeout = int(jc.get("timeout_sec", 300))
        expect_exit = int(jc.get("expect_exit", 0))
        try:
            res = subprocess.run(
                cmd, shell=True, cwd=workdir, env=env, text=True, capture_output=True, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            return {"label": f"json_check:{cmd}", "passed": False, "detail": f"timeout ({timeout}s)"}
        if res.returncode != expect_exit:
            return {
                "label": f"json_check:{cmd}",
                "passed": False,
                "detail": f"exit={res.returncode} (want {expect_exit})",
            }
        try:
            parsed = json.loads(res.stdout)
        except json.JSONDecodeError as exc:
            return {"label": f"json_check:{cmd}", "passed": False, "detail": f"invalid JSON stdout ({exc})"}
        found, value = traverse_json_path(parsed, str(jc["path"]))
        if not found:
            return {
                "label": f"json_check:{jc['path']}",
                "passed": False,
                "detail": f"JSON path {jc['path']!r} not found",
            }
        if "equals" in jc and value != jc["equals"]:
            return {
                "label": f"json_check:{jc['path']}",
                "passed": False,
                "detail": f"got {value!r}, want {jc['equals']!r}",
            }
        if "contains" in jc:
            items = jc["contains"] if isinstance(jc["contains"], list) else [jc["contains"]]
            missing = [item for item in items if item not in value] if isinstance(value, (list, str, dict)) else items
            if missing:
                return {
                    "label": f"json_check:{jc['path']}",
                    "passed": False,
                    "detail": f"missing {missing!r} in {value!r}",
                }
        return {"label": f"json_check:{jc['path']}", "passed": True, "detail": "ok"}

    cmd = str(check_obj.get("run", ""))
    expect_exit = int(check_obj.get("expect_exit", 0))
    timeout = int(check_obj.get("timeout_sec", 600))
    contains = check_obj.get("contains", []) or []
    not_contains = check_obj.get("not_contains", []) or []
    if isinstance(contains, str):
        contains = [contains]
    if isinstance(not_contains, str):
        not_contains = [not_contains]

    try:
        res = subprocess.run(
            cmd, shell=True, cwd=workdir, env=env, text=True, capture_output=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return {"label": cmd, "passed": False, "detail": f"timeout ({timeout}s)"}

    combined = res.stdout + res.stderr
    failures: list[str] = []
    if res.returncode != expect_exit:
        failures.append(f"exit={res.returncode} (want {expect_exit})")
    missing = [sub for sub in contains if sub not in combined]
    if missing:
        failures.append(f"missing={missing}")
    forbidden = [sub for sub in not_contains if sub in combined]
    if forbidden:
        failures.append(f"forbidden={forbidden}")
    if "equals" in check_obj and res.stdout.strip() != str(check_obj["equals"]).strip():
        failures.append(f"stdout={res.stdout.strip()!r} (want {str(check_obj['equals']).strip()!r})")

    return {
        "label": cmd,
        "passed": not failures,
        "detail": "ok" if not failures else "; ".join(failures),
    }


def prepare_workspace(
    source_root: Path, isolation: str, has_mutations: bool
) -> tuple[Path, Any]:
    effective = isolation
    if effective == "auto":
        if not has_mutations:
            effective = "inplace"
        elif is_git_repo(source_root):
            effective = "worktree"
        else:
            effective = "copy"

    if effective == "inplace":
        return source_root, lambda: None

    tmp_base = Path(tempfile.mkdtemp(prefix="sdlc-eval-"))
    target = tmp_base / "ws"

    if effective == "worktree" and is_git_repo(source_root):
        add_res = subprocess.run(
            ["git", "worktree", "add", "--detach", "-q", str(target), "HEAD"],
            cwd=source_root,
            text=True,
            capture_output=True,
            check=False,
        )
        if add_res.returncode == 0:
            def cleanup_wt() -> None:
                subprocess.run(
                    ["git", "worktree", "remove", "--force", str(target)],
                    cwd=source_root,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                shutil.rmtree(tmp_base, ignore_errors=True)

            return target, cleanup_wt

    shutil.copytree(
        source_root,
        target,
        ignore=shutil.ignore_patterns(".git", ".codex", "__pycache__", ".pytest_cache", ".archify"),
    )
    return target, lambda: shutil.rmtree(tmp_base, ignore_errors=True)


def run_agent_cli(cli_spec: str, prompt: str, workdir: Path, timeout_sec: int, extra_env: dict[str, str]) -> tuple[bool, str]:
    env = {**os.environ, **extra_env}
    if "{prompt}" in cli_spec:
        cmd_str = cli_spec.replace("{prompt}", shlex.quote(prompt))
        try:
            res = subprocess.run(
                cmd_str, shell=True, cwd=workdir, env=env, text=True, capture_output=True, timeout=timeout_sec
            )
        except subprocess.TimeoutExpired:
            return False, f"agent timeout ({timeout_sec}s)"
    else:
        argv = shlex.split(cli_spec) + [prompt]
        try:
            res = subprocess.run(
                argv, cwd=workdir, env=env, text=True, capture_output=True, timeout=timeout_sec
            )
        except FileNotFoundError:
            return False, f"agent CLI not found: {argv[0]}"
        except subprocess.TimeoutExpired:
            return False, f"agent timeout ({timeout_sec}s)"
    if res.returncode != 0:
        snippet = (res.stderr or res.stdout).strip()[:200]
        return False, f"agent exit={res.returncode}: {snippet}"
    return True, "ok"


def execute_case(
    case: dict[str, Any],
    source_root: Path,
    mode: str,
    cli_override: str | None,
    isolation_override: str | None,
) -> dict[str, Any]:
    start = time.monotonic()
    has_agent = bool(case.get("agent"))
    should_run_agent = has_agent and mode != "deterministic"
    if has_agent and mode == "deterministic":
        return {
            "id": case["id"],
            "name": case["name"],
            "skipped": True,
            "passed": True,
            "reason": "agent case skipped in deterministic mode",
            "checks": [],
            "duration_sec": 0.0,
        }

    isolation = isolation_override or str(case.get("isolation") or "auto")
    has_mutations = should_run_agent or bool(case.get("setup"))
    workdir, cleanup = prepare_workspace(source_root, isolation, has_mutations)
    extra_env = {
        "EVAL_CASE_ID": str(case["id"]),
        "EVAL_SOURCE_ROOT": str(source_root),
        "EVAL_WORKDIR": str(workdir),
    }

    try:
        for setup_cmd in case.get("setup") or []:
            sres = subprocess.run(
                setup_cmd,
                shell=True,
                cwd=workdir,
                env={**os.environ, **extra_env},
                text=True,
                capture_output=True,
                timeout=300,
            )
            if sres.returncode != 0:
                return {
                    "id": case["id"],
                    "name": case["name"],
                    "skipped": False,
                    "passed": False,
                    "reason": f"setup failed (exit={sres.returncode}): {(sres.stderr or sres.stdout).strip()[:200]}",
                    "checks": [],
                    "duration_sec": round(time.monotonic() - start, 3),
                }

        if should_run_agent:
            agent_cfg = case["agent"]
            cli = cli_override or os.environ.get("AGENT_CLI") or agent_cfg.get("cli")
            if not cli:
                return {
                    "id": case["id"],
                    "name": case["name"],
                    "skipped": False,
                    "passed": False,
                    "reason": "no agent CLI configured (set AGENT_CLI or agent.cli)",
                    "checks": [],
                    "duration_sec": round(time.monotonic() - start, 3),
                }
            timeout_sec = int(agent_cfg.get("timeout_sec", 600))
            agent_env = {**extra_env, **{str(k): str(v) for k, v in (agent_cfg.get("env") or {}).items()}}
            ok_agent, agent_detail = run_agent_cli(
                str(cli), str(case.get("prompt", "")), workdir, timeout_sec, agent_env
            )
            if not ok_agent:
                return {
                    "id": case["id"],
                    "name": case["name"],
                    "skipped": False,
                    "passed": False,
                    "reason": agent_detail,
                    "checks": [],
                    "duration_sec": round(time.monotonic() - start, 3),
                }

        check_results = [run_single_check(chk, workdir, extra_env) for chk in case["checks"]]
        all_ok = all(item["passed"] for item in check_results)
        return {
            "id": case["id"],
            "name": case["name"],
            "skipped": False,
            "passed": all_ok,
            "reason": "ok" if all_ok else "one or more checks failed",
            "checks": check_results,
            "duration_sec": round(time.monotonic() - start, 3),
        }
    finally:
        cleanup()


def detect_regressions(baseline_file: Path, current_results: list[dict[str, Any]]) -> list[str]:
    if not baseline_file.is_file():
        return []
    lines = [line.strip() for line in baseline_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return []
    try:
        latest = json.loads(lines[-1])
    except json.JSONDecodeError:
        return []
    prev_passed = set(latest.get("passed_ids") or [])
    if not prev_passed:
        return []
    return [
        item["id"]
        for item in current_results
        if not item.get("skipped") and not item.get("passed") and item["id"] in prev_passed
    ]


def load_tickets_module() -> Any:
    script = Path(__file__).resolve().parents[2] / "manage-tickets" / "scripts" / "tickets.py"
    spec = importlib.util.spec_from_file_location("sdlc_tickets_for_evals", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load tickets.py from {script}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def scaffold_eval_from_ticket(ticket_id: str, workdir: Path, out_dir: Path) -> dict[str, Any]:
    tickets_mod = load_tickets_module()
    ns = argparse.Namespace(project_root=str(workdir), state_dir=None, main_branch=None)
    ctx = tickets_mod.build_context(ns)
    tickets, _ = tickets_mod.load_tickets(ctx)
    ticket = tickets_mod.require_ticket(tickets, ticket_id)

    repro_tests = list((ticket.get("test_lock") or {}).get("repro_tests") or [])
    checks: list[dict[str, Any]] = []
    if repro_tests:
        checks.append(
            {
                "run": f"pytest {' '.join(repro_tests)} -q",
                "expect_exit": 0,
                "contains": ["passed"],
                "not_contains": ["failed"],
            }
        )
        for test_path in repro_tests:
            checks.append({"file_exists": test_path})
    else:
        checks.append(
            {
                "run": "pytest tests/ -q",
                "expect_exit": 0,
                "contains": ["passed"],
                "not_contains": ["failed"],
            }
        )

    goal = ticket.get("goal") or ticket.get("title") or ticket_id
    payload = {
        "schema_version": 1,
        "id": f"inc-{ticket_id}",
        "name": f"Regression eval for {ticket.get('title') or ticket_id}",
        "category": "incident-regression",
        "source_ticket": ticket_id,
        "added_at": utc_now()[:10],
        "isolation": "worktree",
        "prompt": (
            f"Reproduce and fix the regression from ticket `{ticket_id}`: {goal}. "
            "Do not weaken or delete existing regression tests."
        ),
        "agent": {
            "cli": "claude -p",
            "timeout_sec": 300,
        },
        "checks": checks,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{ticket_id}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ticket": ticket_id, "output": str(target), "eval": payload}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evals_path", nargs="?", help="Directory containing evals/*.json or a single JSON file")
    parser.add_argument("--workdir", default=".", help="Repository/project working directory (default: .)")
    parser.add_argument("--mode", choices=VALID_MODES, default="auto", help="Execution mode (default: auto)")
    parser.add_argument("--no-agent", action="store_true", help="Alias for --mode deterministic")
    parser.add_argument("--agent-cli", help="Override agent CLI command (takes precedence over AGENT_CLI)")
    parser.add_argument("--isolation", choices=VALID_ISOLATIONS, help="Override per-case isolation strategy")
    parser.add_argument("--filter", help="Run only eval cases whose id or name contains this substring")
    parser.add_argument("--min-pass-rate", type=float, default=0.0, help="Fail if case pass rate is below threshold (0..1)")
    parser.add_argument("--record", action="store_true", help="Append run summary JSONL to --record-dir/results.jsonl")
    parser.add_argument("--record-dir", default="evals/results", help="Directory for results.jsonl")
    parser.add_argument("--fail-on-regression", help="Path to previous results.jsonl; fail if a previously passing case fails")
    parser.add_argument("--validate-only", action="store_true", help="Validate eval JSON schemas without running commands")
    parser.add_argument("--rubrics-glob", action="append", help="Optional glob(s) for readiness skill cases.json rubrics to validate")
    parser.add_argument("--scaffold-from-ticket", metavar="TICKET_ID", help="Scaffold an incident regression eval from a Ticket")
    parser.add_argument("--out", default="evals", help="Output directory for --scaffold-from-ticket (default: evals)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output")
    parser.add_argument("--verbose", action="store_true", help="Print per-check details")
    args = parser.parse_args(argv)

    workdir = Path(args.workdir).resolve()

    if args.scaffold_from_ticket:
        out_dir = Path(args.out)
        if not out_dir.is_absolute():
            out_dir = workdir / out_dir
        res = scaffold_eval_from_ticket(args.scaffold_from_ticket, workdir, out_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if not args.evals_path and not args.rubrics_glob:
        parser.error("Provide evals_path, --rubrics-glob, or --scaffold-from-ticket")

    validation_errors: list[str] = []
    cases: list[dict[str, Any]] = []
    if args.evals_path:
        eval_target = Path(args.evals_path)
        if not eval_target.is_absolute():
            eval_target = workdir / eval_target
        cases, load_errors = load_evals(eval_target, args.filter)
        validation_errors.extend(load_errors)

    rubrics_checked: list[str] = []
    for pattern in args.rubrics_glob or []:
        full_pattern = pattern if os.path.isabs(pattern) else str(workdir / pattern)
        matched = sorted(glob.glob(full_pattern, recursive=True))
        if not matched:
            validation_errors.append(f"rubrics-glob matched no files: {pattern}")
        for match_path in matched:
            rubrics_checked.append(match_path)
            validation_errors.extend(validate_rubric_file(Path(match_path)))

    if args.validate_only:
        summary = {
            "ok": not validation_errors,
            "eval_cases": len(cases),
            "rubric_files": len(rubrics_checked),
            "errors": validation_errors,
        }
        if args.as_json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(
                f"Validation {'PASS' if summary['ok'] else 'FAIL'}: "
                f"{summary['eval_cases']} eval case(s), {summary['rubric_files']} rubric file(s)"
            )
            for err in validation_errors:
                print(f"  ERROR: {err}", file=sys.stderr)
        return 0 if summary["ok"] else 1

    if validation_errors:
        for err in validation_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 2

    if not cases:
        print(f"No valid eval cases found in {args.evals_path}", file=sys.stderr)
        return 2

    effective_mode = "deterministic" if args.no_agent else args.mode
    if effective_mode == "auto":
        effective_mode = "full" if (args.agent_cli or os.environ.get("AGENT_CLI")) else "deterministic"

    run_start = time.monotonic()
    results = [
        execute_case(case, workdir, effective_mode, args.agent_cli, args.isolation)
        for case in cases
    ]
    executed = [item for item in results if not item["skipped"]]
    skipped = [item for item in results if item["skipped"]]
    passed_cases = [item for item in executed if item["passed"]]
    failed_cases = [item for item in executed if not item["passed"]]

    total_exec = len(executed)
    pass_rate = (len(passed_cases) / total_exec) if total_exec else 0.0
    duration_sec = round(time.monotonic() - run_start, 3)

    regressions: list[str] = []
    if args.fail_on_regression:
        baseline = Path(args.fail_on_regression)
        if not baseline.is_absolute():
            baseline = workdir / baseline
        regressions = detect_regressions(baseline, executed)

    record = {
        "ts": utc_now(),
        "git_sha": git_out(workdir, "rev-parse", "HEAD") if is_git_repo(workdir) else None,
        "mode": effective_mode,
        "agent_cli": args.agent_cli or os.environ.get("AGENT_CLI") or None,
        "passed_cases": len(passed_cases),
        "total_cases": total_exec,
        "skipped_cases": len(skipped),
        "pass_rate": round(pass_rate, 4),
        "passed_ids": [item["id"] for item in passed_cases],
        "failed_ids": [item["id"] for item in failed_cases],
        "regressions": regressions,
        "duration_sec": duration_sec,
    }

    if args.record:
        rec_dir = Path(args.record_dir)
        if not rec_dir.is_absolute():
            rec_dir = workdir / rec_dir
        rec_dir.mkdir(parents=True, exist_ok=True)
        with (rec_dir / "results.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    below_threshold = total_exec == 0 or pass_rate < args.min_pass_rate
    exit_code = 1 if (below_threshold or regressions) else 0

    if args.as_json:
        print(json.dumps({**record, "results": results, "ok": exit_code == 0}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            if item["skipped"]:
                print(f"SKIP {item['id']} ({item['reason']})")
                continue
            status = "PASS" if item["passed"] else "FAIL"
            ok_checks = sum(1 for c in item["checks"] if c["passed"])
            print(f"{status} {item['id']} ({ok_checks}/{len(item['checks'])} checks, {item['duration_sec']}s)")
            if not item["passed"] and not item["checks"]:
                print(f"    reason: {item['reason']}")
            if args.verbose or not item["passed"]:
                for chk in item["checks"]:
                    mark = "ok" if chk["passed"] else "XX"
                    extra = "" if chk["passed"] else f" :: {chk['detail']}"
                    print(f"    [{mark}] {chk['label']}{extra}")
        print(
            f"Case pass rate: {pass_rate:.0%} ({len(passed_cases)}/{total_exec}, "
            f"skipped={len(skipped)}, mode={effective_mode})"
        )
        if regressions:
            print(f"REGRESSION detected for previously passing cases: {', '.join(regressions)}", file=sys.stderr)
        if below_threshold:
            print(
                f"Below --min-pass-rate {args.min_pass_rate:.0%} (got {pass_rate:.0%})",
                file=sys.stderr,
            )

    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
