from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
TICKETS_SCRIPT = ROOT / "skills/manage-tickets/scripts/tickets.py"
EVAL_INTENT = ROOT / "skills/intent-readiness/scripts/evaluate_intent.py"
EVAL_SPEC = ROOT / "skills/spec-readiness/scripts/evaluate_spec.py"
EVAL_PLAN = ROOT / "skills/plan-readiness/scripts/evaluate_plan.py"
CHECK_IMPL = ROOT / "skills/implementation-check/scripts/check_implementation.py"
PRETOOL_GUARD = ROOT / "skills/implementation-check/scripts/pretool_guard.py"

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
        if key not in ("TICKETS_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "TICKETS_STATE_DIR")
    }
    return {**base, **GIT_ENV}


def git(cwd: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", *arguments], cwd=cwd, env=env(), text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def run_py(script: Path, cwd: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *arguments],
        cwd=cwd,
        env=env(),
        text=True,
        capture_output=True,
        check=False,
    )


def commit_all(cwd: Path, message: str) -> None:
    git(cwd, "add", "-A")
    git(cwd, "commit", "-q", "-m", message)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    main = tmp_path / "repo"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text(".codex/*\n", encoding="utf-8")
    (main / "src").mkdir()
    (main / "tests").mkdir()
    (main / "src/app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (main / "src/auth.py").write_text("PROTECTED = True\n", encoding="utf-8")
    (main / "tests/test_app.py").write_text(
        "def test_add():\n    assert 1 + 1 == 2\n    assert 2 + 2 == 4\n    assert 3 + 3 == 6\n",
        encoding="utf-8",
    )
    (main / "tests/test_legacy.py").write_text("def test_legacy():\n    assert True\n", encoding="utf-8")
    commit_all(main, "init")
    return main


def test_evaluate_intent_and_spec_emit_sha256(tmp_path: Path) -> None:
    intent = tmp_path / "intent.md"
    intent.write_text(
        "# Intent: Demo\n\nType: Feature\n\n"
        + "\n\n".join(
            f"## {h}\n\nConcrete content for {h}."
            for h in (
                "Context and Evidence",
                "User Need and Affected Roles",
                "Current State",
                "Desired Outcome",
                "Expected Behavior",
                "Key Scenarios",
                "Scope",
                "Non-Goals and Must Remain Unchanged",
                "Acceptance",
                "Constraints and Guardrails",
                "Dependencies and Assumptions",
                "Open Questions",
                "Human Approval",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    res1 = run_py(EVAL_INTENT, tmp_path, str(intent), "--type", "feature")
    assert res1.returncode == 0, res1.stdout
    data1 = json.loads(res1.stdout)
    assert data1["structurally_complete"] is True
    assert len(data1["artifact_sha256"]) == 64

    intent.write_text(intent.read_text(encoding="utf-8") + "\nUpdated line.\n", encoding="utf-8")
    data2 = json.loads(run_py(EVAL_INTENT, tmp_path, str(intent), "--type", "feature").stdout)
    assert data2["artifact_sha256"] != data1["artifact_sha256"]

    spec = tmp_path / "spec.md"
    spec.write_text(
        "# Spec: Demo\n\nType: Feature\nIntent: docs/plans/demo/intent.md v1\n\n"
        + "\n\n".join(
            f"## {h}\n\n"
            + (
                "- `FR-001`: System shall work.\n"
                if h == "Functional Requirements"
                else "- `AC-001` verifies `FR-001`: Functional test passes.\n"
                if h == "Acceptance Scenarios and Evals"
                else f"Details for {h}."
            )
            for h in (
                "Intent Traceability",
                "Parent Architecture and Inherited Decisions",
                "Actors, Roles, and Permissions",
                "Workflows, States, Errors, and Recovery",
                "Functional Requirements",
                "Business Rules",
                "Data Requirements",
                "Interfaces and Integrations",
                "Architecture and Technology Impact",
                "Agent, Model, Tool, Memory, and HIL Impact",
                "Security, Privacy, and Compliance",
                "Non-Functional and Operational Requirements",
                "Rollout, Migration, and Rollback",
                "Acceptance Scenarios and Evals",
                "Decision Register",
                "Constraints, Dependencies, Assumptions, and Risks",
                "Requirement Traceability",
                "Open Decisions",
                "Human Approval",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    spec_res = run_py(EVAL_SPEC, tmp_path, str(spec), "--type", "feature")
    assert spec_res.returncode == 0, spec_res.stdout
    spec_data = json.loads(spec_res.stdout)
    assert spec_data["structurally_complete"] is True
    assert len(spec_data["artifact_sha256"]) == 64


def write_feature_plan_bundle(root: Path, *, include_all_layers: bool = True, prose_write_set: bool = False) -> None:
    root.mkdir(parents=True, exist_ok=True)
    tasks_dir = root / "plans/tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    test_body = (
        "| Layer | Scope | Boundary | Owner | Command |\n"
        "|---|---|---|---|---|\n"
        "| Unit | Core math | Isolated | TASK-001 | pytest |\n"
        "| Functional | FR-001 behavior | Real domain | independent-test | pytest |\n"
        "| Integration | Module contracts | Real repo | independent-test | pytest |\n"
        "| Smoke | CLI boot | Minimal runtime | independent-test | python3 -m app |\n"
        "| E2E | AC-001 flow | Local sandbox | independent-test | pytest -m e2e |\n"
        "| Regression | Unchanged behavior | Existing suite | Verifying | pytest |\n"
        if include_all_layers
        else "Run unit tests only."
    )
    plan_sections = []
    for heading in (
        "Outcome and Scope",
        "Current-System Findings",
        "Implementation Strategy",
        "Change-Impact Map",
        "Task Map and Dependencies",
        "Data, API, Event, and Integration Work",
        "Security, Permissions, and Tenant Isolation",
        "Agent, Harness, LLM, Tool, Memory, and HIL Work",
        "UI and Experience Work",
        "Tests, Evals, and Evidence",
        "Integration, Rollout, and Rollback",
        "Risks, Assumptions, and Human Checkpoints",
        "Human Checkpoints",
        "Completion Gate",
        "Human Approval",
    ):
        body = test_body if heading == "Tests, Evals, and Evidence" else f"Details for {heading}."
        plan_sections.append(f"## {heading}\n\n{body}")

    (root / "plan.md").write_text(
        "# Feature Execution Plan: Demo\n\n"
        "ID: FEAT-001\nType: Feature\nStatus: Draft\nVersion: 0.1\n"
        "Specification: docs/plans/demo/spec.md\nSpecification version: 1.0\n"
        "Base revision: abc1234\n\n"
        + "\n\n".join(plan_sections)
        + "\n",
        encoding="utf-8",
    )

    write_set = "various backend components" if prose_write_set else "`src/app.py`, `tests/test_new.py`"
    (tasks_dir / "TASK-001-core.md").write_text(
        f"""# Task Plan: Core

ID: TASK-001
Status: READY FOR AGENT
Parent: FEAT-001
Requirements: FR-001
Depends on: None
Parallel group: None
Parallelization class: Sequential
Primary engineer: Alice
Agent role/runtime: Builder (Codex)
Agent collaboration pattern: Builder-verifier
Agent execution size: Small
Expected agent cycles: 1
Execution location: Local
Repository: demo
Base revision: abc1234
Branch: feat/demo
Worktree: ../wt-demo
Expected write set: {write_set}
Protected files/surfaces: `src/auth.py`
Shared contracts: None
Delegation level: D3
Monitoring level: M1
Supervision units: 1
Overnight-safe: Yes
Integration target/owner: main / Alice
Human checkpoint: None

## Objective

Implement FR-001 cleanly.

## Execution Context

Grounded in src/app.py.

## Implementation Boundary

- Must change: src/app.py
- May change: tests/test_new.py
- Must not change: src/auth.py

## Planned Steps

1. Update src/app.py.
2. Add tests/test_new.py and run pytest.

## Tests and Evals

- Test files to add/update: `tests/test_new.py`
- Test layers & real/mock boundary: Unit and Functional against real domain module
- Commands: `pytest tests/test_new.py`
- Required cases: primary, edge, failure
- Deferred to Verifying (independent-test): Smoke and E2E
- Pass thresholds: exit code 0

## Completion Evidence

Passing pytest output.

## Stop Conditions

Any auth change required.

## Risks and Escalation

Escalate to Alice.

## Required Handoff

Execution report.
""",
        encoding="utf-8",
    )


def test_evaluate_plan_checks_test_boundaries_and_hashes(tmp_path: Path) -> None:
    good = tmp_path / "good"
    write_feature_plan_bundle(good, include_all_layers=True, prose_write_set=False)
    res_good = run_py(EVAL_PLAN, tmp_path, str(good), "--type", "feature")
    assert res_good.returncode == 0, res_good.stdout
    data_good = json.loads(res_good.stdout)
    assert data_good["structurally_complete"] is True
    assert data_good["missing_test_layers"] == []
    assert len(data_good["bundle_sha256"]) == 64
    assert len(data_good["artifact_hashes"]) == 2

    bad_layers = tmp_path / "bad-layers"
    write_feature_plan_bundle(bad_layers, include_all_layers=False, prose_write_set=True)
    res_bad = run_py(EVAL_PLAN, tmp_path, str(bad_layers), "--type", "feature")
    assert res_bad.returncode == 1
    data_bad = json.loads(res_bad.stdout)
    assert "smoke" in data_bad["missing_test_layers"]
    assert "functional" in data_bad["missing_test_layers"]
    assert any("concrete paths or globs" in issue for issue in data_bad["task_issues"]["TASK-001"])


def test_check_implementation_clean_and_drift_detection(repo: Path) -> None:
    # Create Ticket and approved Intent / Spec / Plan
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "new", "demo-feat", "--title", "Demo")
    plan_dir = repo / "docs/plans/demo-feat"
    (plan_dir / "intent.md").write_text("# Intent\n\nDesired outcome: Add multiply.\n", encoding="utf-8")
    (plan_dir / "spec.md").write_text(
        "# Spec\n\n- `FR-001`: Provide multiply.\n- `DEC-001`: Keep pure function in src/app.py.\n"
        "- `AC-001` verifies `FR-001`: multiply(2, 3) == 6.\n",
        encoding="utf-8",
    )
    write_feature_plan_bundle(plan_dir, include_all_layers=True, prose_write_set=False)
    (repo / "REVIEW.md").write_text("# Review rules\n\nNo secrets.\n", encoding="utf-8")
    commit_all(repo, "approve docs")
    base_sha = git(repo, "rev-parse", "HEAD")

    res_m = run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "mandate",
        "demo-feat",
        "--doc",
        "docs/plans/demo-feat/intent.md",
        "--doc",
        "docs/plans/demo-feat/spec.md",
        "--doc",
        "docs/plans/demo-feat/plan.md",
        "--task",
        "TASK-001",
        "--base",
        base_sha,
    )
    assert res_m.returncode == 0, res_m.stderr
    commit_all(repo, "record mandate")

    # Save a local independent-test report under .codex/tickets/reviews/
    reviews_dir = repo / ".codex/tickets/reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    test_report = reviews_dir / "demo-feat-test-abc12345.md"
    test_report.write_text("# Test report\nPASS\n", encoding="utf-8")

    # Clean implementation within Expected write set
    (repo / "src/app.py").write_text(
        "def add(a, b):\n    return a + b\n\ndef multiply(a, b):\n    return a * b\n",
        encoding="utf-8",
    )
    (repo / "tests/test_new.py").write_text("def test_multiply():\n    assert 2 * 3 == 6\n", encoding="utf-8")
    commit_all(repo, "implement TASK-001")

    clean_res = run_py(CHECK_IMPL, repo, "demo-feat", "--project-root", str(repo), "--strict")
    assert clean_res.returncode == 0, clean_res.stdout + clean_res.stderr
    clean = json.loads(clean_res.stdout)
    assert clean["mode"] == "full"
    assert clean["has_hard_flags"] is False
    assert clean["mandate_doc_drift"] == []
    assert clean["boundaries"]["unplanned_files"] == []
    assert clean["boundaries"]["protected_surface_hits"] == []
    assert clean["spec_id_inventory"] == {"AC": ["AC-001"], "DEC": ["DEC-001"], "FR": ["FR-001"]}
    assert "TASK-001" in clean["plan_id_inventory"]["TASK"]
    assert clean["artifacts"]["review_md"].endswith("REVIEW.md")
    assert str(test_report) in clean["local_reviews"]["existing_reports"]

    # Now introduce all deterministic drift violations:
    # 1. Silent post-approval edit to spec.md
    (plan_dir / "spec.md").write_text("# Spec tampered\n", encoding="utf-8")
    # 2. Protected surface edit
    (repo / "src/auth.py").write_text("PROTECTED = False\n", encoding="utf-8")
    # 3. Unplanned file outside Expected write set
    (repo / "src/extra.py").write_text("X = 1\n", encoding="utf-8")
    # 4. Deleted existing test file
    (repo / "tests/test_legacy.py").unlink()
    # 5. Weakened existing test file (net line loss)
    (repo / "tests/test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")

    dirty_res = run_py(CHECK_IMPL, repo, "demo-feat", "--project-root", str(repo), "--strict")
    assert dirty_res.returncode == 1
    dirty = json.loads(dirty_res.stdout)
    assert dirty["has_hard_flags"] is True
    assert any(item["path"].endswith("spec.md") and item["status"] == "modified" for item in dirty["mandate_doc_drift"])
    assert any(hit["path"] == "src/auth.py" for hit in dirty["boundaries"]["protected_surface_hits"])
    assert "src/extra.py" in dirty["boundaries"]["unplanned_files"]
    assert "tests/test_legacy.py" in dirty["tests"]["deleted_test_files"]
    assert any(item["path"] == "tests/test_app.py" for item in dirty["tests"]["test_files_with_net_line_loss"])

    # Task-focused mode
    task_res = run_py(CHECK_IMPL, repo, "demo-feat", "--project-root", str(repo), "--task", "TASK-001")
    assert task_res.returncode == 0
    assert json.loads(task_res.stdout)["mode"] == "task"

    # Fix mode
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "new", "fix-bug", "--title", "Fix", "--kind", "fix")
    fix_res = run_py(CHECK_IMPL, repo, "fix-bug", "--project-root", str(repo))
    assert fix_res.returncode == 0
    assert json.loads(fix_res.stdout)["mode"] == "fix"


def test_check_implementation_role_boundaries_and_readonly_fingerprint(repo: Path) -> None:
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "new", "role-demo", "--title", "Role demo")
    plan_dir = repo / "docs/plans/role-demo"
    (plan_dir / "intent.md").write_text("# Intent\n", encoding="utf-8")
    (plan_dir / "spec.md").write_text("# Spec\n- `FR-001`: Work.\n", encoding="utf-8")
    write_feature_plan_bundle(plan_dir, include_all_layers=True, prose_write_set=False)
    commit_all(repo, "docs")
    base_sha = git(repo, "rev-parse", "HEAD")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "mandate",
        "role-demo",
        "--doc",
        "docs/plans/role-demo/spec.md",
        "--task",
        "TASK-001",
        "--base",
        base_sha,
    )
    (repo / "src/app.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    commit_all(repo, "builder impl")
    pre_test_sha = git(repo, "rev-parse", "HEAD")

    # 1. independent-tester adding a valid test passes test-only write boundary.
    (repo / "tests/test_outer.py").write_text("def test_outer():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    ok_tester = run_py(
        CHECK_IMPL,
        repo,
        "role-demo",
        "--project-root",
        str(repo),
        "--enforce-role",
        "independent-tester",
        "--since",
        pre_test_sha,
    )
    assert ok_tester.returncode == 0, ok_tester.stdout + ok_tester.stderr
    assert json.loads(ok_tester.stdout)["role_boundary_check"]["ok"] is True

    # 2. independent-tester modifying production code OR weakening an existing test fails deterministically.
    (repo / "src/app.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8")
    (repo / "tests/test_app.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
    bad_tester = run_py(
        CHECK_IMPL,
        repo,
        "role-demo",
        "--project-root",
        str(repo),
        "--enforce-role",
        "independent-tester",
        "--since",
        pre_test_sha,
    )
    assert bad_tester.returncode == 1
    rules = {v["rule"] for v in json.loads(bad_tester.stdout)["role_boundary_check"]["violations"]}
    assert "test-only-write-boundary" in rules
    assert "weakened-test-net-loss" in rules

    # Restore clean commit for read-only implementation-checker fingerprint test.
    git(repo, "checkout", "--", "src/app.py", "tests/test_app.py")
    commit_all(repo, "commit valid outer test")

    step0 = json.loads(run_py(CHECK_IMPL, repo, "role-demo", "--project-root", str(repo)).stdout)
    fp = step0["git"]["worktree_fingerprint"]
    assert len(fp) == 64

    # Writing local review report + ledger event does NOT mutate worktree_fingerprint.
    reviews = repo / ".codex/tickets/reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    (reviews / "role-demo-check-12345678.md").write_text("# Report\n", encoding="utf-8")
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "decision", "role-demo", "Ledger note")
    still_clean = run_py(
        CHECK_IMPL,
        repo,
        "role-demo",
        "--project-root",
        str(repo),
        "--enforce-role",
        "implementation-checker",
        "--expect-fingerprint",
        fp,
    )
    assert still_clean.returncode == 0, still_clean.stdout

    # Secretly editing production code during read-only check trips fingerprint verification.
    (repo / "src/app.py").write_text("# sneaky edit\n", encoding="utf-8")
    mutated = run_py(
        CHECK_IMPL,
        repo,
        "role-demo",
        "--project-root",
        str(repo),
        "--enforce-role",
        "implementation-checker",
        "--expect-fingerprint",
        fp,
    )
    assert mutated.returncode == 1
    assert any(
        v["rule"] == "readonly-fingerprint-mismatch"
        for v in json.loads(mutated.stdout)["role_boundary_check"]["violations"]
    )


def run_guard(cwd: Path, event: dict, *extra_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PRETOOL_GUARD), "--project-root", str(cwd), *extra_args],
        input=json.dumps(event),
        cwd=cwd,
        env=env(),
        text=True,
        capture_output=True,
        check=False,
    )


def test_pretool_guard_enforces_role_and_mandate_boundaries(repo: Path) -> None:
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "new",
        "guard-demo",
        "--title",
        "Guard",
        "--attach",
        "--session",
        "gs-1",
    )
    plan_dir = repo / "docs/plans/guard-demo"
    (plan_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
    write_feature_plan_bundle(plan_dir, include_all_layers=True, prose_write_set=False)
    commit_all(repo, "docs")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "mandate",
        "guard-demo",
        "--doc",
        "docs/plans/guard-demo/spec.md",
        "--task",
        "TASK-001",
    )
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "phase", "guard-demo", "Executing")

    # Builder: allowed to edit src/app.py, blocked from Protected surface src/auth.py & locked Mandate spec.md.
    assert (
        run_guard(
            repo,
            {"tool_name": "Edit", "session_id": "gs-1", "tool_input": {"file_path": "src/app.py"}},
            "--role",
            "builder",
        ).returncode
        == 0
    )
    prot_res = run_guard(
        repo,
        {"tool_name": "Edit", "session_id": "gs-1", "tool_input": {"file_path": "src/auth.py"}},
        "--role",
        "builder",
    )
    assert prot_res.returncode == 2 and "Protected surface" in prot_res.stderr
    mandate_res = run_guard(
        repo,
        {"tool_name": "Write", "session_id": "gs-1", "tool_input": {"file_path": "docs/plans/guard-demo/spec.md"}},
        "--role",
        "builder",
    )
    assert mandate_res.returncode == 2 and "Mandate" in mandate_res.stderr

    # independent-tester: allowed in tests/ and .codex/tickets/reviews/, blocked in src/.
    assert (
        run_guard(
            repo,
            {"tool_name": "Write", "session_id": "gs-1", "tool_input": {"file_path": "tests/test_e2e.py"}},
            "--role",
            "independent-tester",
        ).returncode
        == 0
    )
    assert (
        run_guard(
            repo,
            {"tool_name": "Write", "session_id": "gs-1", "tool_input": {"file_path": ".codex/tickets/reviews/r.md"}},
            "--role",
            "independent-tester",
        ).returncode
        == 0
    )
    prod_block = run_guard(
        repo,
        {"tool_name": "Edit", "session_id": "gs-1", "tool_input": {"file_path": "src/app.py"}},
        "--role",
        "independent-tester",
    )
    assert prod_block.returncode == 2 and "test-only" in prod_block.stderr

    # implementation-checker & readiness-evaluator: read-only on repo + blocks mutating bash, allows reviews/ & read-only bash.
    for ro_role in ("implementation-checker", "readiness-evaluator"):
        assert (
            run_guard(
                repo,
                {"tool_name": "Write", "session_id": "gs-1", "tool_input": {"file_path": ".codex/tickets/reviews/a.md"}},
                "--role",
                ro_role,
            ).returncode
            == 0
        )
        assert (
            run_guard(
                repo,
                {"tool_name": "Edit", "session_id": "gs-1", "tool_input": {"file_path": "tests/test_app.py"}},
                "--role",
                ro_role,
            ).returncode
            == 2
        )
        assert (
            run_guard(
                repo,
                {"tool_name": "Bash", "session_id": "gs-1", "tool_input": {"command": "pytest tests/ -q"}},
                "--role",
                ro_role,
            ).returncode
            == 0
        )
        assert (
            run_guard(
                repo,
                {"tool_name": "Bash", "session_id": "gs-1", "tool_input": {"command": "sed -i 's/a/b/' src/app.py"}},
                "--role",
                ro_role,
            ).returncode
            == 2
        )


def test_pretool_guard_fix_rework_test_lock_and_role_autodetect(repo: Path) -> None:
    # 1. Fix ticket: Red phase allows brand-new untracked repro test & git add, but blocks editing committed tests.
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "new",
        "fix-lock",
        "--kind",
        "fix",
        "--title",
        "Fix bug",
        "--attach",
        "--session",
        "fs-1",
    )
    # Existing tracked test in HEAD is blocked for Edit AND destructive Bash.
    edit_existing = run_guard(
        repo,
        {"tool_name": "Edit", "session_id": "fs-1", "tool_input": {"file_path": "tests/test_app.py"}},
        "--role",
        "builder",
    )
    assert edit_existing.returncode == 2 and "test-lock" in edit_existing.stderr
    rm_existing = run_guard(
        repo,
        {"tool_name": "Bash", "session_id": "fs-1", "tool_input": {"command": "rm tests/test_app.py"}},
        "--role",
        "builder",
    )
    assert rm_existing.returncode == 2 and "test-lock" in rm_existing.stderr

    # Brand-new untracked repro test IS allowed during Red phase, and git add/commit + pytest are allowed.
    assert (
        run_guard(
            repo,
            {"tool_name": "Write", "session_id": "fs-1", "tool_input": {"file_path": "tests/test_repro.py"}},
            "--role",
            "builder",
        ).returncode
        == 0
    )
    assert (
        run_guard(
            repo,
            {"tool_name": "Bash", "session_id": "fs-1", "tool_input": {"command": "git add tests/test_repro.py"}},
            "--role",
            "builder",
        ).returncode
        == 0
    )
    assert (
        run_guard(
            repo,
            {"tool_name": "Bash", "session_id": "fs-1", "tool_input": {"command": "pytest tests/test_repro.py -q"}},
            "--role",
            "builder",
        ).returncode
        == 0
    )

    # Once repro test is committed into HEAD, it is automatically locked for Green phase!
    (repo / "tests/test_repro.py").write_text("def test_repro():\n    assert False\n", encoding="utf-8")
    commit_all(repo, "add failing repro test")
    edit_committed_repro = run_guard(
        repo,
        {"tool_name": "Edit", "session_id": "fs-1", "tool_input": {"file_path": "tests/test_repro.py"}},
        "--role",
        "builder",
    )
    assert edit_committed_repro.returncode == 2 and "test-lock" in edit_committed_repro.stderr

    # Editing production code IS allowed during Green phase.
    assert (
        run_guard(
            repo,
            {"tool_name": "Edit", "session_id": "fs-1", "tool_input": {"file_path": "src/app.py"}},
            "--role",
            "builder",
        ).returncode
        == 0
    )

    # Explicit human unlock lifts test-lock with audit trail.
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "test-lock",
        "fix-lock",
        "--unlock",
        "--reason",
        "Human approved fixing typo in test_repro.py",
    )
    assert (
        run_guard(
            repo,
            {"tool_name": "Edit", "session_id": "fs-1", "tool_input": {"file_path": "tests/test_repro.py"}},
            "--role",
            "builder",
        ).returncode
        == 0
    )

    # 2. Feature ticket fail-rework from independent-test (stage=test) strictly locks ALL test edits.
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "new",
        "feat-rework-lock",
        "--title",
        "Feature rework",
        "--attach",
        "--session",
        "rs-1",
    )
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "phase", "feat-rework-lock", "Verifying")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "verify",
        "feat-rework-lock",
        "--stage",
        "test",
        "--verdict",
        "fail-rework",
        "--blocker",
        "tests/test_app.py:2 fails",
        "--sync-phase",
    )
    assert (
        run_guard(
            repo,
            {"tool_name": "Write", "session_id": "rs-1", "tool_input": {"file_path": "tests/test_brand_new.py"}},
            "--role",
            "builder",
        ).returncode
        == 2
    )

    # 3. Auto-detect subagent roles from hook event agent_type (no --role or env var needed).
    lv_block = run_guard(
        repo,
        {"tool_name": "Edit", "agent_type": "sdlc-tickets:lite-verifier", "session_id": "rs-1", "tool_input": {"file_path": "src/app.py"}},
    )
    assert lv_block.returncode == 2 and "lite-verifier" in lv_block.stderr
    it_bash_block = run_guard(
        repo,
        {"tool_name": "Bash", "agent_type": "sdlc-tickets:independent-tester", "session_id": "rs-1", "tool_input": {"command": "sed -i 's/a/b/' src/app.py"}},
    )
    assert it_bash_block.returncode == 2 and "independent-tester" in it_bash_block.stderr


def test_ui_verification_and_lite_tier_auto_escalation(repo: Path) -> None:
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "new", "lite-feat", "--title", "Lite feature")
    plan_dir = repo / "docs/plans/lite-feat"
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "spec.md").write_text("# Spec\n- `FR-001`: Update UI.\n", encoding="utf-8")
    (plan_dir / "plan.md").write_text(
        "# Feature Execution Plan: Lite\n\n"
        "ID: FEAT-001\nType: Feature\nStatus: Approved\nVersion: 1.0\n"
        "Specification: docs/plans/lite-feat/spec.md\nSpecification version: 1.0\n"
        "Base revision: HEAD\nVerification tier: lite\nVerification tier rationale: Single module tweak.\n",
        encoding="utf-8",
    )
    commit_all(repo, "approve lite plan")
    base_sha = git(repo, "rev-parse", "HEAD")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "mandate",
        "lite-feat",
        "--doc",
        "docs/plans/lite-feat/spec.md",
        "--doc",
        "docs/plans/lite-feat/plan.md",
        "--task",
        "TASK-001",
        "--base",
        base_sha,
    )
    commit_all(repo, "mandate")

    # 1. Small single-module UI change stays tier=lite and flags needs_visual_check until screenshot exists.
    (repo / "src/view.html").write_text("<div>Hello</div>\n", encoding="utf-8")
    commit_all(repo, "add view.html")
    chk1 = json.loads(run_py(CHECK_IMPL, repo, "lite-feat", "--project-root", str(repo)).stdout)
    assert chk1["verification_tier"]["declared"] == "lite"
    assert chk1["verification_tier"]["effective"] == "lite"
    assert chk1["verification_tier"]["escalation_required"] is False
    assert chk1["ui_verification"]["ui_files_changed"] == ["src/view.html"]
    assert chk1["ui_verification"]["needs_visual_check"] is True

    # Adding local screenshot evidence clears needs_visual_check and preserves read-only fingerprint for lite-verifier!
    fp = chk1["git"]["worktree_fingerprint"]
    ss_dir = repo / ".codex/tickets/reviews/screenshots"
    ss_dir.mkdir(parents=True, exist_ok=True)
    (ss_dir / "lite-feat-desktop.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    chk2_res = run_py(
        CHECK_IMPL,
        repo,
        "lite-feat",
        "--project-root",
        str(repo),
        "--enforce-role",
        "lite-verifier",
        "--expect-fingerprint",
        fp,
    )
    assert chk2_res.returncode == 0, chk2_res.stdout + chk2_res.stderr
    chk2 = json.loads(chk2_res.stdout)
    assert chk2["ui_verification"]["needs_visual_check"] is False
    assert len(chk2["ui_verification"]["visual_evidence_files"]) == 1

    # 2. Touching > 5 non-test files OR a sensitive path (auth/) triggers deterministic auto-escalation to standard!
    (repo / "auth").mkdir()
    (repo / "auth/policy.py").write_text("ALLOW = False\n", encoding="utf-8")
    for idx in range(5):
        (repo / f"src/m{idx}.py").write_text(f"X = {idx}\n", encoding="utf-8")
    commit_all(repo, "widen scope into auth and 6+ files")
    chk3 = json.loads(run_py(CHECK_IMPL, repo, "lite-feat", "--project-root", str(repo)).stdout)
    assert chk3["verification_tier"]["declared"] == "lite"
    assert chk3["verification_tier"]["effective"] == "standard"
    assert chk3["verification_tier"]["escalation_required"] is True
    reasons = " ".join(chk3["verification_tier"]["escalation_reasons"])
    assert "security/migration/agent-config" in reasons
    assert "exceeds lite limit" in reasons

    # 3. evaluate_plan validates Verification tier values (invalid tier fails structurally_complete).
    bad_plan_dir = repo / "tmp-bad-tier"
    write_feature_plan_bundle(bad_plan_dir, include_all_layers=True, prose_write_set=False)
    p = bad_plan_dir / "plan.md"
    p.write_text(p.read_text(encoding="utf-8").replace("Base revision: abc1234", "Base revision: abc1234\nVerification tier: bogus"), encoding="utf-8")
    ev_bad = run_py(EVAL_PLAN, repo, str(bad_plan_dir), "--type", "feature")
    assert ev_bad.returncode == 1
    assert json.loads(ev_bad.stdout)["invalid_verification_tier"] is True


def test_evaluators_ignore_valid_markdown_code_and_support_lite_plan_tasks(tmp_path: Path) -> None:
    # 1. Markdown links, checkboxes, generics, HTML tags, array syntax, inline code, fenced blocks,
    #    and status tags must NOT trigger false unresolved_markers in intent/spec/plan evaluators.
    rich_body = (
        "参见 [spec.md](docs/plans/demo/spec.md) 与 [Observed] 证据。\n"
        "- [x] 支持 `list[str]`、`Promise<User>`、`<ticket-id>` 与 `<div>` 组件。\n"
        "- [ ] 数组示例 [1, 2, 3] 与 items[0] 边界，条件 a < b && c > d。\n\n"
        "```ts\n"
        "// TODO: sample comment inside fenced code block\n"
        "const list: Array<string> = ['a', 'b'];\n"
        "```\n"
    )
    intent = tmp_path / "intent.md"
    intent.write_text(
        "# Intent: 中文意图\n\nType: Feature\n\n"
        + "\n\n".join(
            f"## {h}\n\n{rich_body}"
            for h in (
                "Context and Evidence",
                "User Need and Affected Roles",
                "Current State",
                "Desired Outcome",
                "Expected Behavior",
                "Key Scenarios",
                "Scope",
                "Non-Goals and Must Remain Unchanged",
                "Acceptance",
                "Constraints and Guardrails",
                "Dependencies and Assumptions",
                "Open Questions",
                "Human Approval",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    res_intent = run_py(EVAL_INTENT, tmp_path, str(intent), "--type", "feature")
    assert res_intent.returncode == 0, res_intent.stdout
    assert json.loads(res_intent.stdout)["unresolved_markers"] == []

    # Real unfilled placeholder must still be caught.
    intent_bad = tmp_path / "intent_bad.md"
    intent_bad.write_text(intent.read_text(encoding="utf-8") + "\nOwner: [Human]\n待补充\n", encoding="utf-8")
    res_intent_bad = run_py(EVAL_INTENT, tmp_path, str(intent_bad), "--type", "feature")
    assert res_intent_bad.returncode == 1
    assert len(json.loads(res_intent_bad.stdout)["unresolved_markers"]) == 2

    spec = tmp_path / "spec.md"
    spec.write_text(
        "# Spec: 中文规格\n\nType: Feature\nIntent: [intent.md](docs/plans/demo/intent.md) v1\n\n"
        + "\n\n".join(
            f"## {h}\n\n"
            + (
                "- `FR-001`: 返回 Promise<User> 与 list[str]。\n"
                if h == "Functional Requirements"
                else "- `AC-001` verifies `FR-001`: 渲染 <Button /> 并通过测试。\n"
                if h == "Acceptance Scenarios and Evals"
                else rich_body
            )
            for h in (
                "Intent Traceability",
                "Parent Architecture and Inherited Decisions",
                "Actors, Roles, and Permissions",
                "Workflows, States, Errors, and Recovery",
                "Functional Requirements",
                "Business Rules",
                "Data Requirements",
                "Interfaces and Integrations",
                "Architecture and Technology Impact",
                "Agent, Model, Tool, Memory, and HIL Impact",
                "Security, Privacy, and Compliance",
                "Non-Functional and Operational Requirements",
                "Rollout, Migration, and Rollback",
                "Acceptance Scenarios and Evals",
                "Decision Register",
                "Constraints, Dependencies, Assumptions, and Risks",
                "Requirement Traceability",
                "Open Decisions",
                "Human Approval",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    res_spec = run_py(EVAL_SPEC, tmp_path, str(spec), "--type", "feature")
    assert res_spec.returncode == 0, res_spec.stdout
    spec_data = json.loads(res_spec.stdout)
    assert spec_data["unresolved_markers"] == []
    assert spec_data["intent_reference_present"] is True

    # 2. Verification tier: lite allows compact 8-field / 5-heading TASK plans without enterprise boilerplate.
    lite_plan = tmp_path / "lite-plan"
    write_feature_plan_bundle(lite_plan, include_all_layers=True, prose_write_set=False)
    master = lite_plan / "plan.md"
    master.write_text(
        master.read_text(encoding="utf-8").replace(
            "Base revision: abc1234",
            "Base revision: abc1234\nVerification tier: lite\nVerification tier rationale: Single module change.",
        ),
        encoding="utf-8",
    )
    (lite_plan / "plans/tasks/TASK-001-core.md").write_text(
        """# Task Plan: Compact Lite Task

ID: TASK-001
Status: READY FOR AGENT
Parent: FEAT-001
Requirements: FR-001
Depends on: None
Base revision: abc1234
Expected write set: `src/app.py`, `tests/test_new.py`
Protected files/surfaces: `src/auth.py`

## Objective

Update `list[str]` handling in src/app.py.

## Implementation Boundary

- Must change: `src/app.py`
- Must not change: `src/auth.py`

## Planned Steps

1. Update src/app.py and verify `<Button />` compatibility.

## Tests and Evals

- Test files to add/update: `tests/test_new.py`
- Commands: `pytest tests/test_new.py -q`

## Completion Evidence

Passing targeted test output.
""",
        encoding="utf-8",
    )
    res_lite = run_py(EVAL_PLAN, tmp_path, str(lite_plan), "--type", "feature")
    assert res_lite.returncode == 0, res_lite.stdout
    lite_data = json.loads(res_lite.stdout)
    assert lite_data["verification_tier"] == "lite"
    assert lite_data["structurally_complete"] is True
    assert lite_data["unresolved_markers"] == []


def test_fix_created_base_frontend_hooks_and_fresh_independent_test_reuse(repo: Path) -> None:
    # 1. Create a feature branch with 7 unrelated files changed vs main.
    git(repo, "checkout", "-q", "-b", "feat/large-branch")
    (repo / "src/hooks").mkdir(parents=True, exist_ok=True)
    (repo / "src/config").mkdir(parents=True, exist_ok=True)
    for idx in range(7):
        (repo / f"src/unrelated_{idx}.py").write_text(f"U = {idx}\n", encoding="utf-8")
    commit_all(repo, "prior large branch work")

    # 2. Open a small --kind fix ticket on top of the large branch and fix 1 React hook + 1 app config file.
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "new",
        "fix-react-hook",
        "--kind",
        "fix",
        "--title",
        "Fix React hook bug",
    )
    (repo / "src/hooks/useCounter.ts").write_text("export const useCounter = () => 1;\n", encoding="utf-8")
    (repo / "src/config/settings.json").write_text('{"theme":"dark"}\n', encoding="utf-8")
    (repo / "tests/test_hook.py").write_text("def test_hook():\n    assert True\n", encoding="utf-8")
    commit_all(repo, "fix react hook bug")

    # Must stay tier=lite: created_base scopes diff to the fix only, and src/hooks/ + src/config/settings.json
    # are NOT false-flagged as agent-config/security surfaces!
    fix_chk = json.loads(run_py(CHECK_IMPL, repo, "fix-react-hook", "--project-root", str(repo)).stdout)
    assert fix_chk["verification_tier"]["declared"] == "lite"
    assert fix_chk["verification_tier"]["effective"] == "lite"
    assert fix_chk["verification_tier"]["escalation_required"] is False
    assert fix_chk["verification_tier"]["non_test_code_files_count"] == 2
    assert fix_chk["verification_tier"]["sensitive_files_changed"] == []

    # Verifying guidance routes fix ticket directly to lite-verifier.
    v_res = json.loads(
        run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "phase", "fix-react-hook", "Verifying").stdout
    )
    assert v_res["next_skill"] == "lite-verifier"

    # 3. Repo-root hooks/hooks.json still DOES escalate as an agent-config surface.
    (repo / "hooks").mkdir(exist_ok=True)
    (repo / "hooks/hooks.json").write_text("{}\n", encoding="utf-8")
    commit_all(repo, "touch plugin hooks")
    esc_chk = json.loads(run_py(CHECK_IMPL, repo, "fix-react-hook", "--project-root", str(repo)).stdout)
    assert esc_chk["verification_tier"]["escalation_required"] is True
    assert "hooks/hooks.json" in esc_chk["verification_tier"]["sensitive_files_changed"]

    # 4. Fresh passing independent-test evidence is reusable by implementation-check until code mutates.
    reviews_dir = repo / ".codex/tickets/reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    report_rel = ".codex/tickets/reviews/fix-react-hook-test.md"
    (repo / report_rel).write_text("# Test report\nPASS\n", encoding="utf-8")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "verify",
        "fix-react-hook",
        "--stage",
        "test",
        "--verdict",
        "pass",
        "--report",
        report_rel,
        "--note",
        "Outer tests green",
    )
    commit_all(repo, "commit test verification event")
    reuse_ok = json.loads(run_py(CHECK_IMPL, repo, "fix-react-hook", "--project-root", str(repo)).stdout)
    assert reuse_ok["local_reviews"]["fresh_independent_test"]["available"] is True
    assert reuse_ok["local_reviews"]["fresh_independent_test"]["reusable_evidence"] is True

    # Editing code after independent-test immediately invalidates reusable_evidence.
    (repo / "src/hooks/useCounter.ts").write_text("export const useCounter = () => 2;\n", encoding="utf-8")
    reuse_stale = json.loads(run_py(CHECK_IMPL, repo, "fix-react-hook", "--project-root", str(repo)).stdout)
    assert reuse_stale["local_reviews"]["fresh_independent_test"]["reusable_evidence"] is False


def test_check_implementation_local_dirs_fallback_fingerprint_immunity_and_worktree_reuse(
    repo: Path, tmp_path: Path
) -> None:
    # Deliberately omit docs/plans/*/local/ from .gitignore to prove explicit script-level immunity.
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "new", "local-check", "--title", "Local check")
    plan_dir = repo / "docs/plans/local-check"
    (plan_dir / "intent.md").write_text("# Intent\n\nDesired outcome: Add UI greeting.\n", encoding="utf-8")
    (plan_dir / "spec.md").write_text("# Spec\n- `FR-001`: Render greeting.\n", encoding="utf-8")
    write_feature_plan_bundle(plan_dir, include_all_layers=True, prose_write_set=False)
    # Widen Expected write set to include src/ui.tsx AND protect docs/plans/local-check/* to test local/ immunity!
    task_file = plan_dir / "plans/tasks/TASK-001-core.md"
    task_file.write_text(
        task_file.read_text(encoding="utf-8")
        .replace(
            "Expected write set: `src/app.py`, `tests/test_new.py`",
            "Expected write set: `src/app.py`, `src/ui.tsx`, `tests/test_new.py`",
        )
        .replace(
            "Protected files/surfaces: `src/auth.py`",
            "Protected files/surfaces: `src/auth.py`, `docs/plans/local-check/*`",
        ),
        encoding="utf-8",
    )
    commit_all(repo, "approve local-check docs")
    base_sha = git(repo, "rev-parse", "HEAD")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "mandate",
        "local-check",
        "--doc",
        "docs/plans/local-check/intent.md",
        "--doc",
        "docs/plans/local-check/spec.md",
        "--doc",
        "docs/plans/local-check/plan.md",
        "--task",
        "TASK-001",
        "--base",
        base_sha,
    )
    commit_all(repo, "mandate local-check")

    # Open a secondary worktree and implement UI + code changes there.
    wt = repo.parent / "wt-local-check"
    git(repo, "worktree", "add", "-q", str(wt), "-b", "feat/local-check")
    run_py(TICKETS_SCRIPT, wt, "--project-root", str(wt), "branch", "local-check", "--task", "TASK-001")
    (wt / "src/ui.tsx").write_text("export const Greeting = () => <p>Hi</p>;\n", encoding="utf-8")
    (wt / "tests/test_new.py").write_text("def test_ui():\n    assert True\n", encoding="utf-8")
    commit_all(wt, "implement UI in secondary worktree")

    repo_real = repo.resolve()
    expected_local = repo_real / "docs/plans/local-check/local"
    expected_reviews = expected_local / "reviews"
    expected_screenshots = expected_local / "screenshots"

    # 1. Running check_implementation from secondary worktree points local_dir/reviews_dir/screenshots_dir
    #    and suggested_report_path to <main-worktree>/docs/plans/local-check/local/...!
    custom_state = tmp_path / "ext-state"
    wt_chk = json.loads(
        run_py(
            CHECK_IMPL,
            wt,
            "local-check",
            "--project-root",
            str(wt),
            "--state-dir",
            str(custom_state),
        ).stdout
    )
    assert wt_chk["local_dir"] == str(expected_local)
    assert wt_chk["reviews_dir"] == str(expected_reviews)
    assert wt_chk["screenshots_dir"] == str(expected_screenshots)
    assert wt_chk["local_reviews"]["local_dir"] == str(expected_local)
    assert wt_chk["local_reviews"]["reviews_dir"] == str(expected_reviews)
    assert wt_chk["local_reviews"]["screenshots_dir"] == str(expected_screenshots)
    assert wt_chk["local_reviews"]["suggested_report_path"].startswith(
        str(expected_reviews / "local-check-check-")
    )
    assert wt_chk["ui_verification"]["needs_visual_check"] is True

    # 2. Backward-compatible fallback: legacy reports/screenshots in <state-dir>/reviews & <state-dir>/screenshots
    #    are discovered when local/ is empty, and new local/ takes priority when populated!
    (custom_state / "reviews").mkdir(parents=True, exist_ok=True)
    (custom_state / "screenshots").mkdir(parents=True, exist_ok=True)
    legacy_rep = custom_state / "reviews/local-check-legacy.md"
    legacy_ss = custom_state / "screenshots/local-check-legacy.png"
    legacy_rep.write_text("# Legacy report\n", encoding="utf-8")
    legacy_ss.write_bytes(b"\x89PNG\r\n\x1a\n")

    fallback_chk = json.loads(
        run_py(
            CHECK_IMPL,
            wt,
            "local-check",
            "--project-root",
            str(wt),
            "--state-dir",
            str(custom_state),
        ).stdout
    )
    assert fallback_chk["local_reviews"]["existing_reports"] == [str(legacy_rep)]
    assert fallback_chk["ui_verification"]["visual_evidence_files"] == [str(legacy_ss)]
    assert fallback_chk["ui_verification"]["needs_visual_check"] is False

    # Now write primary artifacts under <main-worktree>/docs/plans/local-check/local/...
    # Verify priority ordering AND cross-worktree relative `fresh_test_report_exists` resolution!
    expected_reviews.mkdir(parents=True, exist_ok=True)
    expected_screenshots.mkdir(parents=True, exist_ok=True)
    new_test_rep = expected_reviews / "local-check-test-aaaaaaaa.md"
    new_ss = expected_screenshots / "local-check-desktop.png"
    new_test_rep.write_text("# Primary test report\nPASS\n", encoding="utf-8")
    new_ss.write_bytes(b"\x89PNG\r\n\x1a\n")

    run_py(
        TICKETS_SCRIPT,
        wt,
        "--project-root",
        str(wt),
        "--state-dir",
        str(custom_state),
        "verify",
        "local-check",
        "--stage",
        "test",
        "--verdict",
        "pass",
        "--report",
        "docs/plans/local-check/local/reviews/local-check-test-aaaaaaaa.md",
    )
    commit_all(wt, "record test verification in wt")

    pri_chk = json.loads(
        run_py(
            CHECK_IMPL,
            wt,
            "local-check",
            "--project-root",
            str(wt),
            "--state-dir",
            str(custom_state),
        ).stdout
    )
    assert pri_chk["local_reviews"]["existing_reports"][0] == str(new_test_rep)
    assert str(legacy_rep) in pri_chk["local_reviews"]["existing_reports"]
    assert pri_chk["ui_verification"]["visual_evidence_files"][0] == str(new_ss)
    assert pri_chk["local_reviews"]["fresh_independent_test"]["report_exists"] is True
    assert pri_chk["local_reviews"]["fresh_independent_test"]["reusable_evidence"] is True

    # 3. Worktree fingerprint & boundary immunity on main worktree (even without .gitignore):
    git(repo, "merge", "-q", "--no-ff", "feat/local-check", "-m", "merge feat/local-check")
    base_main_chk = json.loads(run_py(CHECK_IMPL, repo, "local-check", "--project-root", str(repo)).stdout)
    fp0 = base_main_chk["git"]["worktree_fingerprint"]

    # Write new reports, screenshots, evals, and backups inside docs/plans/local-check/local/**
    (expected_reviews / "local-check-check-bbbbbbbb.md").write_text("# Audit\nPASS\n", encoding="utf-8")
    (expected_local / "evals").mkdir(parents=True, exist_ok=True)
    (expected_local / "evals/local-run.json").write_text('{"ok": true}\n', encoding="utf-8")
    (expected_local / "backups").mkdir(parents=True, exist_ok=True)
    (expected_local / "backups/snapshot.bak").write_text("backup\n", encoding="utf-8")

    immune_res = run_py(
        CHECK_IMPL,
        repo,
        "local-check",
        "--project-root",
        str(repo),
        "--strict",
        "--enforce-role",
        "implementation-checker",
        "--expect-fingerprint",
        fp0,
    )
    assert immune_res.returncode == 0, immune_res.stdout + immune_res.stderr
    immune = json.loads(immune_res.stdout)
    assert immune["git"]["worktree_fingerprint"] == fp0
    assert immune["git"]["working_tree_dirty"] is False
    assert immune["mandate_doc_drift"] == []
    assert immune["boundaries"]["unplanned_files"] == []
    assert immune["boundaries"]["protected_surface_hits"] == []
    assert immune["role_boundary_check"]["ok"] is True


def test_pretool_guard_local_dir_allowance_legacy_compat_and_traversal_blocking(repo: Path) -> None:
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "new",
        "guard-local",
        "--title",
        "Guard local",
        "--attach",
        "--session",
        "gl-1",
    )
    plan_dir = repo / "docs/plans/guard-local"
    (plan_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
    write_feature_plan_bundle(plan_dir, include_all_layers=True, prose_write_set=False)
    commit_all(repo, "approve guard-local docs")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "mandate",
        "guard-local",
        "--doc",
        "docs/plans/guard-local/spec.md",
        "--task",
        "TASK-001",
    )
    run_py(TICKETS_SCRIPT, repo, "--project-root", str(repo), "phase", "guard-local", "Executing")
    run_py(
        TICKETS_SCRIPT,
        repo,
        "--project-root",
        str(repo),
        "test-lock",
        "guard-local",
        "--lock",
        "--reason",
        "Lock tests during verification/rework",
    )
    commit_all(repo, "record guard-local mandate and test-lock")

    wt = repo.parent / "wt-guard-local"
    git(repo, "worktree", "add", "-q", str(wt), "-b", "feat/guard-local")

    # Create a symlink inside local/ pointing outside to src/ to verify symlink traversal is blocked too!
    local_dir = repo / "docs/plans/guard-local/local"
    local_dir.mkdir(parents=True, exist_ok=True)
    escape_symlink = local_dir / "escape_src"
    escape_symlink.symlink_to(repo / "src")

    # 1. Read-only roles: allow Write & Bash into docs/plans/<id>/local/... (both main worktree & relative)
    #    and legacy .codex/tickets/reviews/..., while blocking every `..`, symlink, and compound-command escape!
    for ro_role in ("implementation-checker", "readiness-evaluator", "lite-verifier"):
        for allowed_path in (
            "docs/plans/guard-local/local/reviews/check.md",
            "docs/plans/guard-local/local/screenshots/home.png",
            "docs/plans/guard-local/local/evals/eval.json",
            "docs/plans/guard-local/local/backups/pre.bak",
            ".codex/tickets/reviews/legacy.md",
            str(repo.resolve() / "docs/plans/guard-local/local/reviews/from-wt.md"),
        ):
            res = run_guard(
                wt,
                {"tool_name": "Write", "session_id": "gl-1", "tool_input": {"file_path": allowed_path}},
                "--role",
                ro_role,
            )
            assert res.returncode == 0, f"{ro_role} failed on allowed path {allowed_path}: {res.stderr}"

        for allowed_cmd in (
            "echo '# Report' > docs/plans/guard-local/local/reviews/check.md",
            f"cat <<'EOF' > {repo.resolve()}/docs/plans/guard-local/local/reviews/heredoc.md\nrm -rf src/app.py\nEOF",
            "echo 'ok' | tee docs/plans/guard-local/local/evals/log.txt",
            "cp /tmp/shot.png docs/plans/guard-local/local/screenshots/shot.png",
            "echo 'legacy' >> .codex/tickets/reviews/legacy.md",
            "pytest tests/ -q 2>&1",
        ):
            res = run_guard(
                wt,
                {"tool_name": "Bash", "session_id": "gl-1", "tool_input": {"command": allowed_cmd}},
                "--role",
                ro_role,
            )
            assert res.returncode == 0, f"{ro_role} failed on allowed cmd {allowed_cmd}: {res.stderr}"

        for escape_path in (
            "docs/plans/guard-local/local/reviews/../../spec.md",
            "docs/plans/guard-local/local/../../../../src/app.py",
            ".codex/tickets/reviews/../../../src/app.py",
            "docs/plans/guard-local/local",
            str(escape_symlink / "app.py"),
        ):
            blk = run_guard(
                repo,
                {"tool_name": "Write", "session_id": "gl-1", "tool_input": {"file_path": escape_path}},
                "--role",
                ro_role,
            )
            assert blk.returncode == 2, f"{ro_role} failed to block {escape_path}"
            assert "docs/plans/<ticket-id>/local/" in blk.stderr

        for escape_cmd in (
            "echo pwn > docs/plans/guard-local/local/reviews/../../spec.md",
            "echo pwn > docs/plans/guard-local/local/../../../../src/app.py",
            "echo pwn > .codex/tickets/reviews/../../../src/app.py",
            "echo ok > docs/plans/guard-local/local/reviews/r.md && rm src/app.py",
            "echo pwn | tee docs/plans/guard-local/local/../../../../src/app.py",
            f"echo pwn > {escape_symlink}/app.py",
        ):
            blk = run_guard(
                repo,
                {"tool_name": "Bash", "session_id": "gl-1", "tool_input": {"command": escape_cmd}},
                "--role",
                ro_role,
            )
            assert blk.returncode == 2, f"{ro_role} failed to block bash {escape_cmd}"
            assert "docs/plans/<ticket-id>/local/" in blk.stderr

    # 2. independent-tester: allowed in tests/ and docs/plans/<id>/local/..., blocked on `..` escape to src/ or spec.md!
    assert (
        run_guard(
            wt,
            {
                "tool_name": "Write",
                "session_id": "gl-1",
                "tool_input": {"file_path": str(repo.resolve() / "docs/plans/guard-local/local/screenshots/s.png")},
            },
            "--role",
            "independent-tester",
        ).returncode
        == 0
    )
    assert (
        run_guard(
            repo,
            {
                "tool_name": "Bash",
                "session_id": "gl-1",
                "tool_input": {"command": "echo '# Test' > docs/plans/guard-local/local/reviews/test.md"},
            },
            "--role",
            "independent-tester",
        ).returncode
        == 0
    )
    for it_escape in (
        "docs/plans/guard-local/local/../../spec.md",
        "docs/plans/guard-local/local/../../../../src/app.py",
        "tests/../src/app.py",
    ):
        assert (
            run_guard(
                repo,
                {"tool_name": "Write", "session_id": "gl-1", "tool_input": {"file_path": it_escape}},
                "--role",
                "independent-tester",
            ).returncode
            == 2
        )
    it_bash_escape = run_guard(
        repo,
        {
            "tool_name": "Bash",
            "session_id": "gl-1",
            "tool_input": {"command": "echo bad > docs/plans/guard-local/local/../../../../src/app.py"},
        },
        "--role",
        "independent-tester",
    )
    assert it_bash_escape.returncode == 2
    assert "docs/plans/<ticket-id>/local/" in it_bash_escape.stderr

    # 3. builder: allowed to save UI screenshots in local/screenshots/, but `..` escapes to Mandate, Protected
    #    surface, or locked test files are all deterministically blocked!
    assert (
        run_guard(
            repo,
            {
                "tool_name": "Write",
                "session_id": "gl-1",
                "tool_input": {"file_path": "docs/plans/guard-local/local/screenshots/ui-round1.png"},
            },
            "--role",
            "builder",
        ).returncode
        == 0
    )
    for builder_escape in (
        "docs/plans/guard-local/local/../spec.md",
        "docs/plans/guard-local/local/reviews/../../spec.md",
        "docs/plans/guard-local/local/../../../../src/auth.py",
        "docs/plans/guard-local/local/../../../../tests/test_app.py",
    ):
        assert (
            run_guard(
                repo,
                {"tool_name": "Edit", "session_id": "gl-1", "tool_input": {"file_path": builder_escape}},
                "--role",
                "builder",
            ).returncode
            == 2
        )
