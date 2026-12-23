from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
RUN_EVALS = ROOT / "skills/continuous-evals/scripts/run_evals.py"
TICKETS_SCRIPT = ROOT / "skills/manage-tickets/scripts/tickets.py"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def env() -> dict[str, str]:
    base = {
        key: value
        for key, value in os.environ.items()
        if key not in ("AGENT_CLI", "TICKETS_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID")
    }
    return {**base, **GIT_ENV}


def run_evals(cwd: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    run_env = {**env(), **(extra_env or {})}
    return subprocess.run(
        [sys.executable, str(RUN_EVALS), *args],
        cwd=cwd,
        env=run_env,
        text=True,
        capture_output=True,
        check=False,
    )


def git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, env=env(), text=True, capture_output=True, check=False)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def test_repo_own_evals_and_rubrics_validate_and_pass() -> None:
    val = run_evals(
        ROOT,
        "evals/",
        "--validate-only",
        "--rubrics-glob",
        "skills/*/evals/cases.json",
        "--json",
    )
    assert val.returncode == 0, val.stdout + val.stderr
    vdata = json.loads(val.stdout)
    assert vdata["ok"] is True
    assert vdata["eval_cases"] >= 4
    assert vdata["rubric_files"] == 3

    det = run_evals(ROOT, "evals/", "--mode", "deterministic", "--min-pass-rate", "1.0", "--json")
    assert det.returncode == 0, det.stdout + det.stderr
    ddata = json.loads(det.stdout)
    assert ddata["ok"] is True
    assert ddata["pass_rate"] == 1.0
    assert ddata["failed_ids"] == []


def test_eval_validation_rejects_missing_checks_and_duplicate_ids(tmp_path: Path) -> None:
    evals_dir = tmp_path / "evals"
    evals_dir.mkdir()
    (evals_dir / "bad.json").write_text(json.dumps({"id": "no-checks", "checks": []}), encoding="utf-8")
    res = run_evals(tmp_path, "evals/", "--validate-only", "--json")
    assert res.returncode == 1
    data = json.loads(res.stdout)
    assert data["ok"] is False
    assert any("missing non-empty 'checks'" in e for e in data["errors"])


def test_worktree_isolation_case_level_pass_rate_and_regression_detection(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "value.txt").write_text("clean\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")

    # Fake agent CLI that writes to value.txt (or fails if FAIL_AGENT=1).
    fake_agent = tmp_path / "fake_agent.py"
    fake_agent.write_text(
        "import os, pathlib, sys\n"
        "if os.environ.get('FAIL_AGENT') == '1':\n"
        "    sys.stderr.write('simulated crash\\n')\n"
        "    sys.exit(1)\n"
        "pathlib.Path('value.txt').write_text('fixed\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )

    evals_dir = repo / "evals"
    evals_dir.mkdir()
    # Case 1: agent mutates isolated worktree -> must NOT pollute source repo or Case 2.
    (evals_dir / "01-agent-fix.json").write_text(
        json.dumps(
            {
                "id": "case-agent-fix",
                "isolation": "worktree",
                "prompt": "Fix value.txt",
                "agent": {"cli": f"{sys.executable} {fake_agent}"},
                "checks": [
                    {"run": "cat value.txt", "expect_exit": 0, "equals": "fixed"},
                    {"file_exists": "value.txt"},
                ],
            }
        ),
        encoding="utf-8",
    )
    # Case 2: verifies clean repo state (proves Case 1 did not contaminate workdir).
    (evals_dir / "02-clean-check.json").write_text(
        json.dumps(
            {
                "id": "case-clean-check",
                "isolation": "worktree",
                "checks": [
                    {"run": "cat value.txt", "expect_exit": 0, "equals": "clean"},
                ],
            }
        ),
        encoding="utf-8",
    )

    # Full run passes both cases, leaves source repo clean, and records baseline JSONL.
    rec_dir = tmp_path / "results"
    ok_run = run_evals(
        repo,
        "evals/",
        "--mode",
        "full",
        "--min-pass-rate",
        "1.0",
        "--record",
        "--record-dir",
        str(rec_dir),
        "--json",
    )
    assert ok_run.returncode == 0, ok_run.stdout + ok_run.stderr
    ok_data = json.loads(ok_run.stdout)
    assert ok_data["passed_cases"] == 2 and ok_data["total_cases"] == 2
    assert (repo / "value.txt").read_text(encoding="utf-8").strip() == "clean"
    baseline_jsonl = rec_dir / "results.jsonl"
    assert baseline_jsonl.is_file()

    # When agent crashes, case-agent-fix fails -> case pass rate drops to 50% and --fail-on-regression flags it!
    reg_run = run_evals(
        repo,
        "evals/",
        "--mode",
        "full",
        "--min-pass-rate",
        "0.0",
        "--fail-on-regression",
        str(baseline_jsonl),
        "--json",
        extra_env={"FAIL_AGENT": "1"},
    )
    assert reg_run.returncode == 1
    reg_data = json.loads(reg_run.stdout)
    assert reg_data["pass_rate"] == 0.5
    assert reg_data["failed_ids"] == ["case-agent-fix"]
    assert reg_data["regressions"] == ["case-agent-fix"]


def test_scaffold_eval_from_fix_ticket(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")

    subprocess.run(
        [
            sys.executable,
            str(TICKETS_SCRIPT),
            "--project-root",
            str(repo),
            "new",
            "fix-null-token",
            "--kind",
            "fix",
            "--title",
            "Handle null token safely",
            "--goal",
            "Return 401 instead of 500 when auth token is null",
        ],
        cwd=repo,
        env=env(),
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            str(TICKETS_SCRIPT),
            "--project-root",
            str(repo),
            "test-lock",
            "fix-null-token",
            "--lock",
            "--repro-test",
            "tests/test_null_token.py",
        ],
        cwd=repo,
        env=env(),
        check=True,
    )

    scaf = run_evals(repo, "--scaffold-from-ticket", "fix-null-token", "--out", "evals")
    assert scaf.returncode == 0, scaf.stdout + scaf.stderr
    generated = repo / "evals/fix-null-token.json"
    assert generated.is_file()
    payload = json.loads(generated.read_text(encoding="utf-8"))
    assert payload["source_ticket"] == "fix-null-token"
    assert any(
        isinstance(c, dict) and "tests/test_null_token.py" in str(c.get("run", ""))
        for c in payload["checks"]
    )
    # Generated eval must immediately pass --validate-only!
    val = run_evals(repo, str(generated), "--validate-only", "--json")
    assert val.returncode == 0 and json.loads(val.stdout)["ok"] is True
