from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/manage-tickets/scripts/tickets.py"
PLUGIN_MANIFEST = ROOT / "plugin.json"
PLUGIN_HOOKS = ROOT / "hooks.json"
CODEX_TEMPLATE = ROOT / "codex/hooks.json.template"
INSTALL_SCRIPT = ROOT / "scripts/install.sh"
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


def run(cwd: Path, *arguments: str, event: dict | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--project-root", str(cwd), *arguments],
        input=json.dumps(event) if event is not None else None,
        cwd=cwd,
        env=env(),
        text=True,
        capture_output=True,
        check=False,
    )


def ok(cwd: Path, *arguments: str, event: dict | None = None):
    result = run(cwd, *arguments, event=event)
    assert result.returncode == 0, result.stderr + result.stdout
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return result.stdout


def commit_all(cwd: Path, message: str) -> None:
    git(cwd, "add", "-A")
    git(cwd, "commit", "-q", "-m", message)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    main = tmp_path / "repo"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text(".codex/*\n", encoding="utf-8")
    (main / "README.md").write_text("demo\n", encoding="utf-8")
    commit_all(main, "init")
    return main


def add_worktree(repo: Path, name: str) -> Path:
    path = repo.parent / f"wt-{name}"
    git(repo, "worktree", "add", "-q", str(path), "-b", name)
    return path


def tickets(cwd: Path, *extra: str) -> dict[str, dict]:
    payload = ok(cwd, "list", "--all", "--json", *extra)
    return {item["id"]: item for item in payload["tickets"]}


def test_new_ticket_writes_committed_files_and_events(repo: Path) -> None:
    result = ok(repo, "new", "follow-up-v2", "--title", "Follow up v2", "--goal", "Better nudges")
    ticket_dir = repo / "docs/plans/follow-up-v2"
    assert (ticket_dir / "ticket.md").read_text(encoding="utf-8").startswith("---\nid: follow-up-v2")
    events = sorted(
        (json.loads(path.read_text()) for path in (ticket_dir / "ticket-events").glob("*.json")),
        key=lambda event: (event["at"], event["seq"]),
    )
    assert [event["type"] for event in events] == ["created", "phase"]
    assert len(result["files"]) == 3
    state = tickets(repo)["follow-up-v2"]
    assert state["phase"] == "Intent" and state["kind"] == "feature"
    assert state["uncommitted"] == [str(repo)]
    duplicate = run(repo, "new", "follow-up-v2", "--title", "again")
    assert duplicate.returncode == 2 and "already exists" in duplicate.stderr


def test_fix_ticket_defaults_to_executing_and_links_parent(repo: Path) -> None:
    ok(repo, "new", "parent-feature", "--title", "Parent")
    ok(repo, "new", "fix-send-bug", "--title", "Fix send", "--kind", "fix", "--parent", "parent-feature")
    state = tickets(repo)
    assert state["fix-send-bug"]["phase"] == "Executing"
    shown = ok(repo, "show", "parent-feature", "--json")
    assert shown["children"] == ["fix-send-bug"]
    missing = run(repo, "new", "orphan", "--title", "x", "--parent", "nope")
    assert missing.returncode == 2


def test_mandate_fingerprints_docs_and_seeds_tasks(repo: Path) -> None:
    ok(repo, "new", "feat-a", "--title", "A")
    spec = repo / "docs/plans/feat-a/spec.md"
    spec.write_text("# Spec\n\nStatus: APPROVED — READY FOR PLAN\n", encoding="utf-8")
    ok(repo, "phase", "feat-a", "Plan")
    result = ok(repo, "mandate", "feat-a", "--doc", "docs/plans/feat-a/spec.md", "--task", "TASK-001", "--task", "TASK-002")
    assert result["docs"][0]["status"] == "APPROVED — READY FOR PLAN"
    assert len(result["docs"][0]["sha256"]) == 64
    shown = ok(repo, "show", "feat-a", "--json")
    assert shown["task_total"] == 2 and shown["task_done"] == 0
    outside = run(repo, "mandate", "feat-a", "--doc", "../outside.md")
    assert outside.returncode == 2


def test_worktree_progress_is_visible_from_main_before_merge_and_survives_cleanup(repo: Path) -> None:
    ok(repo, "new", "feat-b", "--title", "B")
    ok(repo, "mandate", "feat-b", "--task", "TASK-001", "--task", "TASK-002")
    commit_all(repo, "ticket")
    worktree = add_worktree(repo, "feat/b")
    ok(worktree, "branch", "feat-b", "--task", "TASK-001", "--task", "TASK-002")
    ok(worktree, "phase", "feat-b", "Executing")

    # Uncommitted worktree events are already visible from the main checkout.
    seen = tickets(repo)["feat-b"]
    assert seen["phase"] == "Executing"
    assert seen["active_branches"] == ["feat/b"]
    assert seen["uncommitted"] == [str(worktree)]

    blocked = run(repo, "doctor", "--before-cleanup", str(worktree))
    assert blocked.returncode == 1 and "Uncommitted ticket events" in blocked.stdout

    (worktree / "code.py").write_text("x = 1\n", encoding="utf-8")
    ok(worktree, "task", "feat-b", "TASK-001", "--status", "Done")
    commit_all(worktree, "TASK-001 with ticket event")

    # Worktree removed but branch kept: progress is still read from the branch tree.
    cleanup = run(repo, "doctor", "--before-cleanup", str(worktree))
    assert cleanup.returncode == 0, cleanup.stdout
    assert "not on main" in cleanup.stdout
    git(repo, "worktree", "remove", str(worktree))
    after = tickets(repo)["feat-b"]
    assert after["task_done"] == 1 and after["not_on_main"] > 0

    git(repo, "merge", "-q", "--no-ff", "feat/b", "-m", "merge feat/b")
    ok(repo, "integrate", "feat-b", "--branch", "feat/b")
    commit_all(repo, "record integration")
    git(repo, "branch", "-q", "-d", "feat/b")
    merged = tickets(repo)["feat-b"]
    assert merged["active_branches"] == [] and merged["not_on_main"] == 0
    assert merged["task_done"] == 1
    assert ok(repo, "doctor")["ok"] is True


def test_parallel_lanes_merge_without_conflicts(repo: Path) -> None:
    ok(repo, "new", "feat-c", "--title", "C")
    ok(repo, "mandate", "feat-c", "--task", "TASK-001", "--task", "TASK-002")
    commit_all(repo, "ticket")
    lane_one = add_worktree(repo, "lane-1")
    lane_two = add_worktree(repo, "lane-2")
    ok(lane_one, "task", "feat-c", "TASK-001", "--status", "Done")
    commit_all(lane_one, "lane 1")
    ok(lane_two, "task", "feat-c", "TASK-002", "--status", "Done")
    commit_all(lane_two, "lane 2")
    git(repo, "merge", "-q", "--no-ff", "lane-1", "-m", "m1")
    git(repo, "merge", "-q", "--no-ff", "lane-2", "-m", "m2")
    state = tickets(repo)["feat-c"]
    assert state["task_done"] == 2 and state["not_on_main"] == 0


def test_deleted_unmerged_branch_is_reported(repo: Path) -> None:
    ok(repo, "new", "feat-d", "--title", "D")
    commit_all(repo, "ticket")
    git(repo, "checkout", "-q", "-b", "feat/d")
    ok(repo, "branch", "feat-d")
    commit_all(repo, "branch event")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "feat/d", "-m", "merge")
    git(repo, "branch", "-q", "-d", "feat/d")
    report = run(repo, "doctor")
    assert report.returncode == 1 and "deleted without an integrated event" in report.stdout


def test_session_binding_handoff_and_shared_state_across_worktrees(repo: Path) -> None:
    ok(repo, "new", "feat-e", "--title", "E")
    commit_all(repo, "ticket")
    worktree = add_worktree(repo, "feat/e")
    binding = ok(worktree, "attach", "feat-e", "--session", "thr_1", "--first-request", "implement E")
    assert binding["binding"]["ticket"] == "feat-e"
    # Shared state lives in the main worktree, whichever worktree runs the command.
    assert ok(worktree, "path").strip() == str(repo / ".codex/tickets")
    ok(worktree, "handoff", "--session", "thr_1", "--summary", "Half done", "--set-next-step", "Write tests", "--add-file", "code.py")
    current = ok(repo, "current", "--session", "thr_1")
    assert current["assignment"]["next_steps"] == ["Write tests"]
    milestone = ok(worktree, "handoff", "--session", "thr_1", "--milestone")
    assert milestone["file"].endswith(".json")
    assert tickets(repo)["feat-e"]["next_steps"] == ["Write tests"]
    # Re-attaching the same session reuses its assignment; a new session gets a new one.
    again = ok(worktree, "attach", "feat-e", "--session", "thr_1")
    assert again["binding"]["assignment"] == binding["binding"]["assignment"]
    other = ok(repo, "attach", "feat-e", "--session", "thr_2")
    assert other["previous_assignment"]["summary"] == "Half done"
    assert ok(repo, "detach", "--session", "thr_2")["detached"] is True
    unbound = run(repo, "handoff", "--session", "thr_2", "--summary", "x")
    assert unbound.returncode == 2 and "not bound" in unbound.stderr


def test_followups_and_done_guard(repo: Path) -> None:
    ok(repo, "new", "feat-f", "--title", "F")
    ok(repo, "mandate", "feat-f", "--task", "TASK-001")
    assert ok(repo, "followup", "feat-f", "--open", "Edge case")["followup"] == "FU-001"
    assert ok(repo, "followup", "feat-f", "--open", "Another")["followup"] == "FU-002"
    guarded = run(repo, "phase", "feat-f", "Done")
    assert guarded.returncode == 2 and "open tasks" in guarded.stderr
    ok(repo, "task", "feat-f", "TASK-001", "--status", "Done")
    ok(repo, "followup", "feat-f", "--close", "FU-001")
    ok(repo, "followup", "feat-f", "--close", "FU-002", "--note", "won't do")
    unverified = run(repo, "phase", "feat-f", "Done")
    assert unverified.returncode == 2 and "implementation-check" in unverified.stderr
    ok(repo, "verify", "feat-f", "--verdict", "pass", "--note", "Verified cleanly")
    ok(repo, "phase", "feat-f", "Done")
    assert tickets(repo)["feat-f"]["phase"] == "Done"
    assert "feat-f" not in {item["id"] for item in ok(repo, "list", "--json")["tickets"]}


def test_session_start_hook_routes_or_restores(repo: Path) -> None:
    ok(repo, "new", "feat-g", "--title", "G")
    commit_all(repo, "ticket")
    worktree = add_worktree(repo, "feat/g")
    ok(worktree, "branch", "feat-g")
    startup = ok(worktree, "hook", event={"hook_event_name": "SessionStart", "source": "startup", "session_id": "thr_9"})
    context = startup["hookSpecificOutput"]["additionalContext"]
    assert "Branch match: feat-g" in context and "thr_9" in context

    ok(worktree, "attach", "feat-g", "--session", "thr_9")
    ok(worktree, "handoff", "--session", "thr_9", "--summary", "Wired the API", "--set-next-step", "Add UI")
    compact = ok(worktree, "hook", event={"hook_event_name": "SessionStart", "source": "compact", "session_id": "thr_9"})
    restored = compact["hookSpecificOutput"]["additionalContext"]
    assert "bound to ticket `feat-g`" in restored and "Add UI" in restored

    precompact = ok(worktree, "hook", event={"hook_event_name": "PreCompact", "trigger": "auto", "session_id": "thr_9"})
    assert precompact == {"continue": True}
    assert list((repo / ".codex/tickets/checkpoints").glob("*thr_9*.json"))

    broken = run(worktree, "hook", event=None)
    assert broken.returncode == 0 and json.loads(broken.stdout) == {"continue": True}


def test_board_renders_self_contained_html(repo: Path, tmp_path: Path) -> None:
    ok(repo, "new", "feat-h", "--title", "Board <script>alert(1)</script>")
    output = tmp_path / "board.html"
    data = tmp_path / "board.json"
    result = ok(repo, "board", "--output", str(output), "--json-output", str(data))
    assert result["tickets"] == 1
    assert result["opened"] is None
    html = output.read_text(encoding="utf-8")
    assert "/*__BOARD_DATA__*/" not in html and "feat-h" in html
    assert "</script>alert" not in html  # embedded data cannot close the script tag
    assert json.loads(data.read_text())["tickets"][0]["id"] == "feat-h"


def test_board_opens_rendered_html(repo: Path, tmp_path: Path) -> None:
    recorder = tmp_path / "opener.sh"
    log = tmp_path / "opened.txt"
    recorder.write_text(
        "#!/bin/sh\nprintf '%s' \"$1\" > " + str(log) + "\n", encoding="utf-8"
    )
    recorder.chmod(0o755)
    output = tmp_path / "board.html"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--project-root", str(repo), "board", "--output", str(output), "--open"],
        cwd=repo,
        env={**env(), "TICKETS_OPENER": str(recorder)},
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["opened"] is True
    assert log.read_text(encoding="utf-8") == str(output)
    assert output.is_file()


def test_invalid_ids_and_event_files_are_rejected(repo: Path) -> None:
    assert run(repo, "new", "Bad_ID", "--title", "x").returncode == 2
    ok(repo, "new", "feat-i", "--title", "I")
    broken = repo / "docs/plans/feat-i/ticket-events/20260101T000000Z-abcdef.json"
    broken.write_text("{not json", encoding="utf-8")
    payload = ok(repo, "list", "--json")
    assert any("invalid event" in warning for warning in payload["warnings"])
    assert "feat-i" in {item["id"] for item in payload["tickets"]}


def test_antigravity_session_start_hook_routes_and_restores(repo: Path) -> None:
    ok(repo, "new", "feat-agy", "--title", "AGY")
    commit_all(repo, "ticket")
    worktree = add_worktree(repo, "feat/agy")
    ok(worktree, "branch", "feat-agy")
    startup = ok(
        worktree,
        "hook",
        "--runtime",
        "antigravity",
        event={
            "hookEventName": "SessionStart",
            "conversationId": "conv-1234",
            "workspacePaths": [str(worktree)],
            "cwd": str(worktree),
        },
    )
    msg = startup["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "Branch match: feat-agy" in msg and "conv-1234" in msg

    ok(worktree, "attach", "feat-agy", "--session", "conv-1234")
    ok(worktree, "handoff", "--session", "conv-1234", "--summary", "Ready to test", "--set-next-step", "Run pytest")
    bound = ok(
        worktree,
        "hook",
        "--runtime",
        "antigravity",
        event={"hookEventName": "SessionStart", "conversationId": "conv-1234"},
    )
    restored = bound["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "bound to ticket `feat-agy`" in restored and "Run pytest" in restored

    broken = run(worktree, "hook", "--runtime", "antigravity", event=None)
    assert broken.returncode == 0 and json.loads(broken.stdout) == {}


def test_feature_phase_guidance_maps_to_readiness_skills(repo: Path) -> None:
    created = ok(repo, "new", "feat-sdlc", "--title", "SDLC")
    assert created["next_skill"] == "intent-readiness"
    assert "intent.md" in created["guidance"]

    ok(repo, "phase", "feat-sdlc", "Spec")
    attached = ok(repo, "attach", "feat-sdlc", "--session", "s-sdlc")
    assert attached["next_skill"] == "spec-readiness"

    hook = ok(
        repo,
        "hook",
        "--runtime",
        "antigravity",
        event={"hookEventName": "SessionStart", "conversationId": "s-sdlc"},
    )
    msg = hook["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "spec-readiness" in msg and "docs/plans/feat-sdlc/spec.md" in msg

    ok(repo, "phase", "feat-sdlc", "Executing")
    attached_exec = ok(repo, "attach", "feat-sdlc", "--session", "s-sdlc")
    assert "next_skill" not in attached_exec

    fix = ok(repo, "new", "fix-quick", "--title", "Quick fix", "--kind", "fix")
    assert "next_skill" not in fix


def test_plugin_hook_resolves_target_workspace_and_ignores_non_git(repo: Path, tmp_path: Path) -> None:
    ok(repo, "new", "feat-cross", "--title", "Cross repo")
    commit_all(repo, "ticket")
    sub = repo / "src"
    sub.mkdir()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "hook", "--runtime", "antigravity"],
        input=json.dumps(
            {
                "hookEventName": "SessionStart",
                "conversationId": "conv-plugin-test",
                "cwd": str(sub),
                "workspacePaths": [str(repo)],
            }
        ),
        cwd=ROOT,  # simulate running from plugin directory, not target repo
        env=env(),
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    msg = payload["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "feat-cross" in msg and str(repo) in msg

    plain = tmp_path / "plain-dir"
    plain.mkdir()
    noop = subprocess.run(
        [sys.executable, str(SCRIPT), "hook", "--runtime", "antigravity"],
        input=json.dumps(
            {
                "hookEventName": "SessionStart",
                "conversationId": "conv-plain",
                "cwd": str(plain),
                "workspacePaths": [str(plain)],
            }
        ),
        cwd=ROOT,
        env=env(),
        text=True,
        capture_output=True,
        check=False,
    )
    assert noop.returncode == 0 and json.loads(noop.stdout) == {}


def test_master_branch_auto_detection(tmp_path: Path) -> None:
    master_repo = tmp_path / "master-repo"
    master_repo.mkdir()
    git(master_repo, "init", "-q", "-b", "master")
    (master_repo / "README.md").write_text("demo\n", encoding="utf-8")
    commit_all(master_repo, "init")
    ok(master_repo, "new", "feat-master", "--title", "Master default")
    commit_all(master_repo, "ticket")
    state = tickets(master_repo)["feat-master"]
    assert state["not_on_main"] == 0


def _run_installer(
    *args: str,
    home: Path | None = None,
    registry: Path | None = None,
    script: Path = INSTALL_SCRIPT,
    cwd: Path = ROOT,
) -> subprocess.CompletedProcess[str]:
    run_env = env()
    if home is not None:
        run_env["HOME"] = str(home)
    if registry is not None:
        run_env["SDLC_TICKETS_REGISTRY"] = str(registry)
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=cwd,
        env=run_env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_plugin_bundle_and_project_installer(repo: Path, tmp_path: Path) -> None:
    expected_skills = (
        "manage-tickets",
        "intent-readiness",
        "spec-readiness",
        "plan-readiness",
        "readiness-eval",
        "lite-verifier",
        "independent-test",
        "implementation-check",
        "continuous-evals",
        "commit-code-changes",
        "board",
    )
    manifest = json.loads(PLUGIN_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["name"] == "sdlc-tickets"
    for skill in expected_skills:
        assert (ROOT / "skills" / skill / "SKILL.md").is_file()
    for agent_file in (
        "readiness-evaluator.md",
        "lite-verifier.md",
        "independent-tester.md",
        "implementation-checker.md",
    ):
        assert (ROOT / "agents" / agent_file).is_file()
    assert (ROOT / "rules/AGENTS.md").is_file()

    agy_config = json.loads(PLUGIN_HOOKS.read_text(encoding="utf-8"))
    handlers = agy_config["sdlc-tickets"]["SessionStart"]
    assert len(handlers) == 1
    assert handlers[0]["command"].endswith(" hook --runtime antigravity")

    # 1. --agy --project installs only the Antigravity workspace plugin bundle.
    reg_file = tmp_path / "test-installs.json"
    agy_only = _run_installer("--agy", "--project", str(repo), registry=reg_file)
    assert agy_only.returncode == 0, agy_only.stderr + agy_only.stdout
    plugin_dir = repo / ".agents/plugins/sdlc-tickets"
    assert (plugin_dir / "plugin.json").is_file()
    assert (plugin_dir / "hooks.json").is_file()
    assert (plugin_dir / "skills/manage-tickets/scripts/tickets.py").is_file()
    assert (plugin_dir / "skills/readiness-eval/SKILL.md").is_file()
    assert (plugin_dir / "skills/independent-test/SKILL.md").is_file()
    assert (plugin_dir / "skills/implementation-check/scripts/check_implementation.py").is_file()
    assert (plugin_dir / "skills/implementation-check/scripts/pretool_guard.py").is_file()
    assert (plugin_dir / "agents/implementation-checker.md").is_file()
    assert not (repo / ".agents/skills").exists()
    assert not (repo / ".codex/hooks.json").exists()

    # 2. --codex --project installs real skill copies into .agents/skills/ and safely merges .codex/hooks.json.
    codex_repo = tmp_path / "codex-repo"
    codex_repo.mkdir()
    git(codex_repo, "init", "-q", "-b", "main")
    (codex_repo / "README.md").write_text("codex demo\n", encoding="utf-8")
    commit_all(codex_repo, "init")

    unrelated_skill = codex_repo / ".agents/skills/custom-other/SKILL.md"
    unrelated_skill.parent.mkdir(parents=True)
    unrelated_skill.write_text("---\nname: custom-other\ndescription: keep me\n---\n", encoding="utf-8")
    (codex_repo / ".codex").mkdir()
    (codex_repo / ".codex/hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [{"hooks": [{"type": "command", "command": "echo other-tool"}]}],
                    "PreToolUse": [{"hooks": [{"type": "command", "command": "echo guard"}]}],
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    codex_only = _run_installer("--codex", "--project", str(codex_repo), registry=reg_file)
    assert codex_only.returncode == 0, codex_only.stderr + codex_only.stdout
    assert not (codex_repo / ".agents/plugins").exists()
    assert unrelated_skill.is_file()
    for skill in expected_skills:
        skill_path = codex_repo / ".agents/skills" / skill
        assert skill_path.is_dir() and not skill_path.is_symlink()
        assert (skill_path / "SKILL.md").is_file()

    # Re-running is idempotent and preserves third-party hooks while adding PreToolUse guard.
    codex_rerun = _run_installer("--codex", "--project", str(codex_repo), registry=reg_file)
    assert codex_rerun.returncode == 0, codex_rerun.stderr + codex_rerun.stdout
    codex_hooks = json.loads((codex_repo / ".codex/hooks.json").read_text(encoding="utf-8"))
    assert len(codex_hooks["hooks"]["PreToolUse"]) == 2
    assert codex_hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "echo guard"
    assert "pretool_guard.py" in codex_hooks["hooks"]["PreToolUse"][1]["hooks"][0]["command"]
    session_entries = codex_hooks["hooks"]["SessionStart"]
    assert len(session_entries) == 2
    assert session_entries[0]["hooks"][0]["command"] == "echo other-tool"
    for hook_name, idx in (("PreCompact", 0), ("SessionStart", 1)):
        command = codex_hooks["hooks"][hook_name][idx]["hooks"][0]["command"]
        assert ".agents/skills/manage-tickets/scripts/tickets.py" in command
        assert command.endswith(" hook")

    # --no-guard removes sdlc-tickets PreToolUse while preserving third-party PreToolUse and SessionStart/PreCompact.
    no_guard_res = _run_installer("--codex", "--project", str(codex_repo), "--no-guard", registry=reg_file)
    assert no_guard_res.returncode == 0, no_guard_res.stderr + no_guard_res.stdout
    ng_hooks = json.loads((codex_repo / ".codex/hooks.json").read_text(encoding="utf-8"))
    assert len(ng_hooks["hooks"]["PreToolUse"]) == 1
    assert ng_hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "echo guard"
    assert len(ng_hooks["hooks"]["SessionStart"]) == 2

    # Generated Codex hook command executes end-to-end and hints the .agents/skills script path.
    session_cmd = codex_hooks["hooks"]["SessionStart"][1]["hooks"][0]["command"]
    hook_run = subprocess.run(
        ["sh", "-c", session_cmd],
        cwd=codex_repo,
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "cx-1"}),
        env=env(),
        text=True,
        capture_output=True,
        check=False,
    )
    assert hook_run.returncode == 0, hook_run.stderr + hook_run.stdout
    hook_ctx = json.loads(hook_run.stdout)["hookSpecificOutput"]["additionalContext"]
    assert ".agents/skills/manage-tickets/scripts/tickets.py" in hook_ctx

    # 3. --codex --project --no-hooks skips .codex/hooks.json.
    no_hooks_repo = tmp_path / "no-hooks-repo"
    no_hooks_repo.mkdir()
    no_hooks = _run_installer("--codex", "--project", str(no_hooks_repo), "--no-hooks", registry=reg_file)
    assert no_hooks.returncode == 0, no_hooks.stderr + no_hooks.stdout
    assert (no_hooks_repo / ".agents/skills/manage-tickets/scripts/tickets.py").is_file()
    assert not (no_hooks_repo / ".codex/hooks.json").exists()

    # 4. --agy --codex --project installs plugin and symlinks .agents/skills/* without duplicating files.
    both_repo = tmp_path / "both-repo"
    both_repo.mkdir()
    both = _run_installer("--agy", "--codex", "--project", str(both_repo), registry=reg_file)
    assert both.returncode == 0, both.stderr + both.stdout
    assert (both_repo / ".agents/plugins/sdlc-tickets/plugin.json").is_file()
    for skill in expected_skills:
        link = both_repo / ".agents/skills" / skill
        assert link.is_symlink()
        assert os.readlink(link) == f"../plugins/sdlc-tickets/skills/{skill}"
        assert (link / "SKILL.md").is_file()
    both_hooks = json.loads((both_repo / ".codex/hooks.json").read_text(encoding="utf-8"))
    for hook_name in ("PreCompact", "SessionStart"):
        command = both_hooks["hooks"][hook_name][0]["hooks"][0]["command"]
        assert ".agents/skills/manage-tickets/scripts/tickets.py" in command
        assert command.endswith(" hook")


def test_installer_global_modes_and_validation(repo: Path, tmp_path: Path) -> None:
    # 1. --agy --global installs only into $HOME/.gemini/config/plugins/sdlc-tickets.
    home_agy = tmp_path / "home-agy"
    home_agy.mkdir()
    res_agy = _run_installer("--agy", "--global", home=home_agy)
    assert res_agy.returncode == 0, res_agy.stderr + res_agy.stdout
    assert (home_agy / ".gemini/config/plugins/sdlc-tickets/plugin.json").is_file()
    assert not (home_agy / ".agents/skills").exists()
    assert not (home_agy / ".codex/hooks.json").exists()

    # 2. --codex --global installs skills into $HOME/.agents/skills/ and merges $HOME/.codex/hooks.json.
    home_codex = tmp_path / "home-codex"
    (home_codex / ".agents/skills/existing-skill").mkdir(parents=True)
    (home_codex / ".agents/skills/existing-skill/SKILL.md").write_text("---\nname: existing-skill\n---\n", encoding="utf-8")
    (home_codex / ".codex").mkdir(parents=True)
    (home_codex / ".codex/hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {"hooks": [{"type": "command", "command": "echo keep-orca"}]},
                        {
                            "matcher": "^(startup|resume|compact)$",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 ".agents/plugins/sdlc-tickets/skills/manage-tickets/scripts/tickets.py" hook',
                                }
                            ],
                        },
                    ],
                    "Stop": [{"hooks": [{"type": "command", "command": "echo keep-stop"}]}],
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    res_codex = _run_installer("--codex", "--global", home=home_codex)
    assert res_codex.returncode == 0, res_codex.stderr + res_codex.stdout
    assert not (home_codex / ".gemini/config/plugins/sdlc-tickets").exists()
    assert (home_codex / ".agents/skills/existing-skill/SKILL.md").is_file()
    assert (home_codex / ".agents/skills/manage-tickets/scripts/tickets.py").is_file()
    assert not (home_codex / ".agents/skills/manage-tickets").is_symlink()

    # Re-run stays idempotent and upgrades old plugin hook path to $HOME/.agents/skills/...
    assert _run_installer("--codex", "--global", home=home_codex).returncode == 0
    global_hooks = json.loads((home_codex / ".codex/hooks.json").read_text(encoding="utf-8"))
    assert global_hooks["hooks"]["Stop"][0]["hooks"][0]["command"] == "echo keep-stop"
    assert len(global_hooks["hooks"]["SessionStart"]) == 2
    assert global_hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "echo keep-orca"
    global_cmd = global_hooks["hooks"]["SessionStart"][1]["hooks"][0]["command"]
    assert "$HOME/.agents/skills/manage-tickets/scripts/tickets.py" in global_cmd

    # Execute the global hook inside a real Git repo and a plain non-Git directory.
    run_env = {**env(), "HOME": str(home_codex)}
    git_run = subprocess.run(
        ["sh", "-c", global_cmd],
        cwd=repo,
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "g-1"}),
        env=run_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert git_run.returncode == 0, git_run.stderr + git_run.stdout
    assert str(home_codex / ".agents/skills/manage-tickets/scripts/tickets.py") in (
        json.loads(git_run.stdout)["hookSpecificOutput"]["additionalContext"]
    )
    plain = tmp_path / "plain"
    plain.mkdir()
    plain_run = subprocess.run(
        ["sh", "-c", global_cmd],
        cwd=plain,
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "g-2"}),
        env=run_env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert plain_run.returncode == 0 and json.loads(plain_run.stdout) == {"continue": True}

    # 3. --agy --codex --global installs both independently (non-symlink copies under ~/.agents/skills).
    home_both = tmp_path / "home-both"
    home_both.mkdir()
    res_both = _run_installer("--agy", "--codex", "--global", home=home_both)
    assert res_both.returncode == 0, res_both.stderr + res_both.stdout
    assert (home_both / ".gemini/config/plugins/sdlc-tickets/plugin.json").is_file()
    assert (home_both / ".agents/skills/manage-tickets/SKILL.md").is_file()
    assert not (home_both / ".agents/skills/manage-tickets").is_symlink()
    assert (home_both / ".codex/hooks.json").is_file()

    # 4. Validation guards: missing target, missing scope, conflicting scopes, missing project arg, bad JSON.
    assert _run_installer("--project", str(repo)).returncode == 2
    assert _run_installer("--codex").returncode == 2
    assert _run_installer("--codex", "--project", str(repo), "--global").returncode == 2
    assert _run_installer("--codex", "--project").returncode == 2
    assert _run_installer("--codex", "--project", str(tmp_path / "does-not-exist")).returncode == 2

    broken_home = tmp_path / "home-broken"
    (broken_home / ".codex").mkdir(parents=True)
    bad_hooks = broken_home / ".codex/hooks.json"
    bad_hooks.write_text("{not valid json", encoding="utf-8")
    broken_res = _run_installer("--codex", "--global", home=broken_home)
    assert broken_res.returncode != 0 and "not valid JSON" in broken_res.stderr
    assert bad_hooks.read_text(encoding="utf-8") == "{not valid json"


def test_claude_code_hook_contract(repo: Path) -> None:
    startup = ok(
        repo,
        "hook",
        "--runtime",
        "claude",
        event={"hook_event_name": "SessionStart", "source": "startup", "session_id": "cc-1"},
    )
    context = startup["hookSpecificOutput"]["additionalContext"]
    assert startup["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "Project workflow rules" in context and "commit-code-changes" in context

    codex = ok(repo, "hook", event={"hook_event_name": "SessionStart", "source": "startup", "session_id": "cc-1"})
    assert "Project workflow rules" not in codex["hookSpecificOutput"]["additionalContext"]

    ok(repo, "new", "feat-cc", "--title", "Claude", "--attach", "--session", "cc-1")
    bound = ok(
        repo,
        "hook",
        "--runtime",
        "claude",
        event={"hook_event_name": "SessionStart", "source": "resume", "session_id": "cc-1"},
    )
    bound_context = bound["hookSpecificOutput"]["additionalContext"]
    assert "bound to ticket `feat-cc`" in bound_context
    assert "Project workflow rules" in bound_context

    precompact = run(
        repo,
        "hook",
        "--runtime",
        "claude",
        event={"hook_event_name": "PreCompact", "trigger": "manual", "session_id": "cc-1"},
    )
    assert precompact.returncode ==0
    assert precompact.stdout == "" # stdout would become compaction instructions
    assert list((repo / ".codex/tickets/checkpoints").glob("*cc-1*.json"))

def test_claude_code_plugin_bundle() -> None:
    manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "sdlc-tickets"
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    assert marketplace["plugins"][0]["name"] == "sdlc-tickets"
    assert marketplace["plugins"][0]["source"] == "./"

    hooks = json.loads((ROOT / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert set(hooks) == {"SessionStart", "PreCompact", "PreToolUse"}
    assert hooks["SessionStart"][0]["matcher"] == "startup|resume|clear|compact|fork"
    for name in ("SessionStart", "PreCompact"):
        command = hooks[name][0]["hooks"][0]["command"]
        assert "${CLAUDE_PLUGIN_ROOT}" in command
        assert command.endswith("hook --runtime claude")
    guard_cmd = hooks["PreToolUse"][0]["hooks"][0]["command"]
    assert "${CLAUDE_PLUGIN_ROOT}" in guard_cmd
    assert "pretool_guard.py" in guard_cmd


def test_verifying_gate_staleness_and_fix_soft_warning(repo: Path, tmp_path: Path) -> None:
    ok(repo, "new", "feat-v", "--title", "Verify gate", "--attach", "--session", "sv-1")
    ok(repo, "mandate", "feat-v", "--task", "TASK-001")
    commit_all(repo, "ticket created")

    worktree = add_worktree(repo, "feat/v")
    ok(worktree, "branch", "feat-v", "--task", "TASK-001")
    (worktree / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    ok(worktree, "task", "feat-v", "TASK-001", "--status", "Done")
    verifying = ok(worktree, "phase", "feat-v", "Verifying")
    assert verifying["next_skill"] == "implementation-check"
    assert "independent-test" in verifying["guidance"]
    commit_all(worktree, "implement TASK-001")

    # Task-scoped verification alone does not satisfy full feature Done gate.
    ok(worktree, "verify", "feat-v", "--verdict", "pass", "--scope", "task", "--task", "TASK-001")
    assert tickets(worktree)["feat-v"]["verification_status"] == "task-only"
    assert run(worktree, "phase", "feat-v", "Done").returncode == 2

    # Failing full verification blocks Done.
    ok(worktree, "verify", "feat-v", "--verdict", "fail-drift", "--note", "Bypassed DEC-001")
    assert tickets(worktree)["feat-v"]["verification_status"] == "failed"
    failed_done = run(worktree, "phase", "feat-v", "Done")
    assert failed_done.returncode == 2 and "failed" in failed_done.stderr

    # Passing full verification stays fresh across committing the event AND merging into main!
    ok(
        worktree,
        "verify",
        "feat-v",
        "--verdict",
        "pass",
        "--evaluator-mode",
        "isolated-subagent",
        "--report",
        ".codex/tickets/reviews/feat-v-check-12345678.md",
        "--note",
        "All checks passed",
    )
    commit_all(worktree, "record passing verification event")
    assert tickets(worktree)["feat-v"]["verification_status"] == "verified"

    # Unrelated commit on main before merging feat/v must NOT invalidate feat/v's verification.
    (repo / "unrelated.txt").write_text("main moved\n", encoding="utf-8")
    commit_all(repo, "unrelated main commit")
    git(repo, "merge", "-q", "--no-ff", "feat/v", "-m", "merge feat/v")
    ok(repo, "integrate", "feat-v", "--branch", "feat/v")
    commit_all(repo, "record integrate")
    assert tickets(repo)["feat-v"]["verification_status"] == "verified"

    # Editing tracked code after verification makes it stale (both uncommitted and committed).
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert tickets(repo)["feat-v"]["verification_status"] == "stale"
    assert run(repo, "phase", "feat-v", "Done").returncode == 2
    commit_all(repo, "post-verify code edit")
    stale_ticket = tickets(repo)["feat-v"]
    assert stale_ticket["verification_status"] == "stale"
    assert run(repo, "phase", "feat-v", "Done").returncode == 2

    # Re-verifying at the new commit unblocks Done, and board renders verification info.
    ok(repo, "verify", "feat-v", "--verdict", "pass-with-followups", "--note", "Re-verified")
    commit_all(repo, "re-verify")
    assert tickets(repo)["feat-v"]["verification_status"] == "verified-with-followups"
    board_out = tmp_path / "verify-board.html"
    board_json = tmp_path / "verify-board.json"
    ok(repo, "board", "--output", str(board_out), "--json-output", str(board_json))
    assert "verified-with-followups" in board_out.read_text(encoding="utf-8")
    assert json.loads(board_json.read_text())["tickets"][0]["verification_status"] == "verified-with-followups"
    ok(repo, "phase", "feat-v", "Done")
    assert tickets(repo)["feat-v"]["phase"] == "Done"

    # Feature Done can be explicitly waived with --force.
    ok(repo, "new", "feat-waive", "--title", "Waived")
    waived = ok(repo, "phase", "feat-waive", "Done", "--force")
    assert waived["phase"] == "Done" and any("--force" in w for w in waived.get("warnings", []))

    # Fix ticket is warned, never blocked, when marked Done without verification.
    ok(repo, "new", "fix-soft", "--title", "Small fix", "--kind", "fix")
    fix_done = ok(repo, "phase", "fix-soft", "Done")
    assert fix_done["phase"] == "Done"
    assert any("without a fresh passing verification" in w for w in fix_done.get("warnings", []))


def test_verifying_feedback_loop_auto_rework_fuse_and_drift_escalation(repo: Path, tmp_path: Path) -> None:
    ok(repo, "new", "feat-loop", "--title", "Feedback loop", "--attach", "--session", "loop-1")
    plan_dir = repo / "docs/plans/feat-loop"
    (plan_dir / "spec.md").write_text("# Spec v1\n", encoding="utf-8")
    ok(repo, "mandate", "feat-loop", "--doc", "docs/plans/feat-loop/spec.md", "--task", "TASK-001")
    ok(repo, "phase", "feat-loop", "Executing")
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8")
    ok(repo, "task", "feat-loop", "TASK-001", "--status", "Done")
    ok(repo, "phase", "feat-loop", "Verifying")
    commit_all(repo, "initial impl")

    # 1. Outer-loop independent-test failure feeds structured blockers back and syncs phase -> Executing (round 1/2).
    test_fail = ok(
        repo,
        "verify",
        "feat-loop",
        "--stage",
        "test",
        "--verdict",
        "fail-rework",
        "--blocker",
        "tests/test_e2e.py:12 — empty input returns 500 instead of 400",
        "--affected-task",
        "TASK-001",
        "--report",
        ".codex/tickets/reviews/feat-loop-test-11111111.md",
        "--note",
        "E2E empty input failed",
        "--sync-phase",
        "--session",
        "loop-1",
    )
    assert test_fail["stage"] == "test"
    assert test_fail["rework_round"] == 1
    assert test_fail["rework_fuse_tripped"] is False
    assert test_fail["next_action"] == "auto-rework"
    assert test_fail["auto_rework_allowed"] is True
    assert test_fail["phase_synced"] == "Executing"
    assert test_fail["handoff_updated"] is True
    assert "AUTO-REWORK REQUIRED" in test_fail["guidance"]

    # SessionStart Hook & show immediately surface structured blockers and local report path.
    hook_rework = ok(
        repo,
        "hook",
        "--runtime",
        "claude",
        event={"hook_event_name": "SessionStart", "source": "resume", "session_id": "loop-1"},
    )
    ctx_rework = hook_rework["hookSpecificOutput"]["additionalContext"]
    assert "AUTO-REWORK REQUIRED" in ctx_rework
    assert "empty input returns 500 instead of 400" in ctx_rework
    assert "feat-loop-test-11111111.md" in ctx_rework

    # 2. Builder fixes code in Executing -> Hook detects rework edits and guides re-verifying.
    (repo / "app.py").write_text("X = 2\n", encoding="utf-8")
    commit_all(repo, "rework round 1 fix")
    hook_after_edit = ok(
        repo,
        "hook",
        "--runtime",
        "claude",
        event={"hook_event_name": "SessionStart", "source": "resume", "session_id": "loop-1"},
    )
    assert "Auto-rework in progress" in hook_after_edit["hookSpecificOutput"]["additionalContext"]

    # 3. Re-enter Verifying -> independent-test passes -> status is tests-passed (still blocks Done until check passes).
    ok(repo, "phase", "feat-loop", "Verifying")
    test_pass = ok(
        repo,
        "verify",
        "feat-loop",
        "--stage",
        "test",
        "--verdict",
        "pass",
        "--report",
        ".codex/tickets/reviews/feat-loop-test-22222222.md",
        "--note",
        "All outer-loop tests green",
    )
    assert test_pass["next_action"] == "proceed-to-check"
    assert test_pass["next_skill"] == "implementation-check"
    assert tickets(repo)["feat-loop"]["verification_status"] == "tests-passed"
    assert run(repo, "phase", "feat-loop", "Done").returncode == 2

    # 4. implementation-check fails -> round 2/2 auto-rework still allowed and transitions to Executing.
    check_fail_2 = ok(
        repo,
        "verify",
        "feat-loop",
        "--stage",
        "check",
        "--verdict",
        "fail-rework",
        "--blocker",
        "app.py:1 — missing idempotency guard",
        "--sync-phase",
    )
    assert check_fail_2["rework_round"] == 2
    assert check_fail_2["rework_fuse_tripped"] is False
    assert check_fail_2["next_action"] == "auto-rework"
    assert check_fail_2["phase_synced"] == "Executing"

    # 5. A 3rd consecutive fail-rework trips the 2-round fuse and halts in Blocked for human escalation.
    (repo / "app.py").write_text("X = 3\n", encoding="utf-8")
    ok(repo, "phase", "feat-loop", "Verifying")
    commit_all(repo, "rework round 2 fix")
    check_fail_3 = ok(
        repo,
        "verify",
        "feat-loop",
        "--stage",
        "check",
        "--verdict",
        "fail-rework",
        "--blocker",
        "app.py:1 — race condition persists",
        "--sync-phase",
    )
    assert check_fail_3["rework_round"] == 3
    assert check_fail_3["rework_fuse_tripped"] is True
    assert check_fail_3["next_action"] == "escalate-fuse"
    assert check_fail_3["auto_rework_allowed"] is False
    assert check_fail_3["phase_synced"] == "Blocked"
    assert any("fuse tripped" in w.lower() for w in check_fail_3["warnings"])

    hook_fuse = ok(
        repo,
        "hook",
        "--runtime",
        "claude",
        event={"hook_event_name": "SessionStart", "source": "resume", "session_id": "loop-1"},
    )
    assert "REWORK FUSE TRIPPED" in hook_fuse["hookSpecificOutput"]["additionalContext"]

    # 6. Design/Spec drift immediately halts in Blocked (never auto-reworked) and surfaces structured drift items.
    ok(repo, "phase", "feat-loop", "Verifying")
    drift = ok(
        repo,
        "verify",
        "feat-loop",
        "--stage",
        "check",
        "--verdict",
        "fail-drift",
        "--drift-item",
        "DEC-001: bypassed repository layer",
        "--report",
        ".codex/tickets/reviews/feat-loop-check-drift.md",
        "--sync-phase",
        "--session",
        "loop-1",
    )
    assert drift["next_action"] == "escalate-drift"
    assert drift["auto_rework_allowed"] is False
    assert drift["phase_synced"] == "Blocked"
    assert "DRIFT ESCALATION" in drift["guidance"]
    assert "DEC-001: bypassed repository layer" in drift["guidance"]

    # Board renders feedback & drift state cleanly.
    board_out = tmp_path / "loop-board.html"
    board_json = tmp_path / "loop-board.json"
    ok(repo, "board", "--output", str(board_out), "--json-output", str(board_json))
    board_ticket = json.loads(board_json.read_text(encoding="utf-8"))["tickets"][0]
    assert board_ticket["verification_feedback"]["action"] == "escalate-drift"
    assert board_ticket["verification_feedback"]["drift_items"] == ["DEC-001: bypassed repository layer"]

    # 7. Refreshing mandate after human Choice B resets rework counter and fuse cleanly.
    (plan_dir / "spec.md").write_text("# Spec v2 (revised)\n", encoding="utf-8")
    ok(repo, "mandate", "feat-loop", "--doc", "docs/plans/feat-loop/spec.md", "--task", "TASK-001")
    after_mandate = tickets(repo)["feat-loop"]
    assert after_mandate["rework_round"] == 0
    assert after_mandate["rework_fuse_tripped"] is False

    # 8. Final passing check clears blockers and unblocks Done.
    ok(repo, "phase", "feat-loop", "Verifying")
    commit_all(repo, "revised mandate and impl")
    final_pass = ok(
        repo,
        "verify",
        "feat-loop",
        "--stage",
        "check",
        "--verdict",
        "pass",
        "--session",
        "loop-1",
        "--note",
        "Aligned with Spec v2",
    )
    assert final_pass["next_action"] == "ready-for-acceptance"
    assert final_pass["rework_round"] == 0
    assert final_pass["handoff_updated"] is True
    cur = ok(repo, "current", "--session", "loop-1")
    assert cur["assignment"]["blockers"] == []
    commit_all(repo, "record final verification")
    ok(repo, "phase", "feat-loop", "Done")
    assert tickets(repo)["feat-loop"]["phase"] == "Done"


def test_verification_tiers_test_lock_and_eval_case_links(repo: Path, tmp_path: Path) -> None:
    # 1. Lite feature tier recorded via mandate and surfaced in Verifying guidance + board.
    ok(repo, "new", "feat-lite", "--title", "Small config tweak")
    ok(repo, "mandate", "feat-lite", "--task", "TASK-001", "--tier", "lite")
    ok(repo, "task", "feat-lite", "TASK-001", "--status", "Done")
    verifying = ok(repo, "phase", "feat-lite", "Verifying")
    assert verifying["next_skill"] == "lite-verifier"
    assert "tier=lite" in verifying["guidance"] and "lite-verifier" in verifying["guidance"]
    ok(repo, "verify", "feat-lite", "--verdict", "pass", "--tier", "lite", "--note", "Lite verifier passed")
    assert tickets(repo)["feat-lite"]["verification_tier"] == "lite"
    assert ok(repo, "show", "feat-lite", "--json")["latest_verification"]["tier"] == "lite"
    ok(repo, "phase", "feat-lite", "Done")

    # 2. Strict feature tier surfaces Continuous Evals + human critical-path review guidance.
    ok(repo, "new", "feat-strict", "--title", "Auth boundary change")
    ok(repo, "mandate", "feat-strict", "--task", "TASK-001", "--tier", "strict")
    strict_v = ok(repo, "phase", "feat-strict", "Verifying")
    assert "tier=strict" in strict_v["guidance"] and "Continuous Evals" in strict_v["guidance"]

    # 3. Fix ticket: automatic tracked-only test-lock, explicit lock/unlock, and soft eval reminder on Done.
    (repo / "evals").mkdir()
    ok(repo, "new", "fix-eval-demo", "--title", "Fix crash", "--kind", "fix")
    fix_state = tickets(repo)["fix-eval-demo"]
    assert fix_state["verification_tier"] == "lite"
    assert fix_state["test_lock"]["effective_mode"] == "tracked-only"
    assert fix_state["test_lock"]["active"] is True

    # Explicit lock upgrades to strict and records repro test.
    locked = ok(
        repo,
        "test-lock",
        "fix-eval-demo",
        "--lock",
        "--repro-test",
        "tests/test_repro.py",
        "--reason",
        "Red test committed",
    )
    assert locked["test_lock"]["effective_mode"] == "strict"
    assert locked["test_lock"]["repro_tests"] == ["tests/test_repro.py"]

    # Unlock without --reason is rejected; with --reason succeeds and is audited.
    assert run(repo, "test-lock", "fix-eval-demo", "--unlock").returncode == 2
    unlocked = ok(
        repo,
        "test-lock",
        "fix-eval-demo",
        "--unlock",
        "--reason",
        "Human approved updating expected error text",
    )
    assert unlocked["test_lock"]["effective_mode"] == "unlocked"
    assert unlocked["test_lock"]["active"] is False

    # Marking fix Done when evals/ exists without linked eval_case emits non-blocking soft warning.
    done_warn = ok(repo, "phase", "fix-eval-demo", "Done")
    assert any("scaffold-from-ticket" in w for w in done_warn.get("warnings", []))

    # Linking --eval-case suppresses the eval warning and renders in board JSON.
    ok(repo, "new", "fix-with-eval", "--title", "Fix with eval", "--kind", "fix")
    ok(
        repo,
        "verify",
        "fix-with-eval",
        "--verdict",
        "pass",
        "--tier",
        "lite",
        "--eval-case",
        "evals/fix-with-eval.json",
        "--note",
        "Verified with eval",
    )
    done_clean = ok(repo, "phase", "fix-with-eval", "Done")
    assert not any("scaffold-from-ticket" in w for w in done_clean.get("warnings", []))
    board_json = tmp_path / "tier-board.json"
    ok(repo, "board", "--output", str(tmp_path / "tier-board.html"), "--json-output", str(board_json))
    by_id = {t["id"]: t for t in json.loads(board_json.read_text(encoding="utf-8"))["tickets"]}
    assert by_id["fix-with-eval"]["eval_cases"] == ["evals/fix-with-eval.json"]
    assert by_id["feat-lite"]["verification_tier"] == "lite"


def test_ticket_local_dir_worktree_resolution_ignore_and_doctor_gitignore_warning(
    repo: Path, tmp_path: Path
) -> None:
    ok(repo, "new", "feat-local", "--title", "Per-ticket local storage")
    ok(repo, "mandate", "feat-local", "--task", "TASK-001")
    commit_all(repo, "create feat-local")

    worktree = add_worktree(repo, "feat/local")
    ok(worktree, "branch", "feat-local", "--task", "TASK-001")
    (worktree / "feature.py").write_text("READY = True\n", encoding="utf-8")
    ok(worktree, "task", "feat-local", "TASK-001", "--status", "Done")
    ok(worktree, "phase", "feat-local", "Verifying")
    commit_all(worktree, "implement TASK-001")

    repo_real = repo.resolve()
    expected_local = repo_real / "docs/plans/feat-local/local"

    # 1. Parameterless `path` stays backward-compatible (<main-worktree>/.codex/tickets).
    assert ok(repo, "path").strip() == str(repo_real / ".codex/tickets")
    assert ok(worktree, "path").strip() == str(repo_real / ".codex/tickets")

    # 2. From a temporary worktree (even with --state-dir overridden), ticket local/ always resolves to main worktree!
    custom_state = tmp_path / "custom-state"
    assert (
        ok(worktree, "--state-dir", str(custom_state), "path", "feat-local").strip()
        == str(expected_local)
    )
    assert ok(worktree, "path", "feat-local", "--reviews").strip() == str(expected_local / "reviews")
    assert ok(worktree, "path", "feat-local", "--screenshots").strip() == str(expected_local / "screenshots")
    assert ok(worktree, "path", "feat-local", "--evals").strip() == str(expected_local / "evals")
    assert ok(worktree, "path", "feat-local", "--backups").strip() == str(expected_local / "backups")
    assert ok(worktree, "path", "feat-local", "--diagrams").strip() == str(expected_local / "diagrams")
    assert ok(worktree, "path", "--ticket", "feat-local", "--subdir", "reviews").strip() == str(
        expected_local / "reviews"
    )
    assert ok(worktree, "path", "--ticket", "feat-local", "--subdir", "diagrams").strip() == str(
        expected_local / "diagrams"
    )
    path_json = ok(worktree, "path", "feat-local", "--reviews", "--json")
    assert path_json["main_worktree"] == str(repo_real)
    assert path_json["local_dir"] == str(expected_local)
    assert path_json["reviews_dir"] == str(expected_local / "reviews")
    assert path_json["screenshots_dir"] == str(expected_local / "screenshots")
    assert path_json["diagrams_dir"] == str(expected_local / "diagrams")
    assert path_json["path"] == str(expected_local / "reviews")

    diagrams_json = ok(worktree, "path", "feat-local", "--diagrams", "--json")
    assert diagrams_json["diagrams_dir"] == str(expected_local / "diagrams")
    assert diagrams_json["path"] == str(expected_local / "diagrams")

    # Invalid invocations are cleanly rejected.
    assert run(worktree, "path", "--reviews").returncode == 2
    assert run(worktree, "path", "--diagrams").returncode == 2
    assert run(worktree, "path", "../escape").returncode == 2

    # 3. Even before .gitignore includes docs/plans/*/local/, untracked/modified files under local/
    #    must NOT pollute load_tickets, uncommitted event checks, verification freshness, or phase Done!
    for sub_name in ("reviews", "screenshots", "evals", "backups", "diagrams"):
        (expected_local / sub_name).mkdir(parents=True, exist_ok=True)
    report_path = expected_local / "reviews/feat-local-check-12345678.md"
    report_path.write_text("# Implementation Check\nPASS\n", encoding="utf-8")
    (expected_local / "screenshots/feat-local-home.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (expected_local / "evals/broken.json").write_text("{not valid event json", encoding="utf-8")
    (expected_local / "backups/20260101T000000Z-abcdef.json").write_text("{bad backup", encoding="utf-8")
    (expected_local / "diagrams/candidate.json").write_text("{not a ticket event", encoding="utf-8")
    (expected_local / "diagrams/spec-arch.html").write_text("<html></html>\n", encoding="utf-8")

    listed = ok(repo, "list", "--all", "--json")
    assert listed["warnings"] == []
    assert tickets(repo)["feat-local"]["uncommitted"] == []

    # Record passing verification, commit event, then write more local/ artifacts (and even stage/commit one
    # in a repo lacking .gitignore) — verification must stay fresh and phase Done must succeed!
    ok(
        worktree,
        "verify",
        "feat-local",
        "--verdict",
        "pass",
        "--report",
        "docs/plans/feat-local/local/reviews/feat-local-check-12345678.md",
        "--note",
        "Clean check",
    )
    commit_all(worktree, "record verification")

    git(repo, "merge", "-q", "--no-ff", "feat/local", "-m", "merge feat/local")
    ok(repo, "integrate", "feat-local", "--branch", "feat/local")
    commit_all(repo, "record integrate")

    # Mutate local/ files after verification (untracked, staged, and committed) — must not mark stale!
    (expected_local / "reviews/post-verify-note.md").write_text("extra local note\n", encoding="utf-8")
    git(repo, "add", "-f", "docs/plans/feat-local/local/reviews/post-verify-note.md")
    assert tickets(repo)["feat-local"]["verification_status"] == "verified"
    git(repo, "commit", "-q", "-m", "accidental local note commit")
    assert tickets(repo)["feat-local"]["verification_status"] == "verified"

    done_res = ok(repo, "phase", "feat-local", "Done")
    assert done_res["phase"] == "Done"
    commit_all(repo, "mark feat-local Done")

    # 4. doctor emits a non-blocking warning when docs/plans/*/local/ is not gitignored, and clears once ignored.
    doc_before = ok(repo, "doctor")
    assert doc_before["ok"] is True
    assert any("docs/plans/*/local/" in w for w in doc_before["warnings"])

    cleanup_doc = ok(repo, "doctor", "--before-cleanup", str(worktree))
    assert cleanup_doc["ok"] is True

    (repo / ".gitignore").write_text(".codex/*\ndocs/plans/*/local/\n", encoding="utf-8")
    doc_after = ok(repo, "doctor")
    assert doc_after["ok"] is True
    assert not any("docs/plans/*/local/" in w for w in doc_after["warnings"])


def test_export_archify_diagram_cli_validation(tmp_path: Path) -> None:
    export_script = SCRIPT.parent / "export_archify_diagram.sh"
    assert export_script.is_file()

    help_res = subprocess.run(
        ["bash", str(export_script), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_res.returncode == 0
    assert "--preset" in help_res.stdout
    assert "editorial" in help_res.stdout

    missing_args = subprocess.run(
        ["bash", str(export_script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_args.returncode == 2

    bad_preset = subprocess.run(
        [
            "bash",
            str(export_script),
            str(tmp_path / "missing.html"),
            str(tmp_path / "out.png"),
            "--preset",
            "neon-pink",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_preset.returncode == 2
    assert "preset" in bad_preset.stderr.lower()

    missing_input = subprocess.run(
        ["bash", str(export_script), str(tmp_path / "missing.html"), str(tmp_path / "out.png")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_input.returncode == 2
    assert "not found" in missing_input.stderr.lower()


def test_plugin_update_detection_registry_discover_and_upgrade_all(tmp_path: Path) -> None:
    # Build an isolated copy of the plugin source repository with its own Git history.
    src_repo = tmp_path / "sdlc-tickets-src"
    shutil.copytree(
        ROOT,
        src_repo,
        ignore=shutil.ignore_patterns(".git", ".pytest_cache", "__pycache__", ".archify", "*.pyc"),
    )
    git(src_repo, "init", "-q", "-b", "master")
    commit_all(src_repo, "initial plugin source")
    initial_sha = git(src_repo, "rev-parse", "HEAD")
    src_installer = src_repo / "scripts/install.sh"

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    proj_both = workspace / "proj-both"
    proj_codex = workspace / "proj-codex"
    for p in (proj_both, proj_codex):
        p.mkdir()
        git(p, "init", "-q", "-b", "main")
        (p / "README.md").write_text(f"# {p.name}\n", encoding="utf-8")
        commit_all(p, "init")

    reg_file = tmp_path / "registry" / "installs.json"

    # 1. Install into two repos with different target/flag combinations.
    r1 = _run_installer(
        "--agy", "--codex", "--project", str(proj_both),
        registry=reg_file, script=src_installer, cwd=src_repo,
    )
    assert r1.returncode == 0, r1.stderr + r1.stdout
    r2 = _run_installer(
        "--codex", "--no-guard", "--project", str(proj_codex),
        registry=reg_file, script=src_installer, cwd=src_repo,
    )
    assert r2.returncode == 0, r2.stderr + r2.stdout

    meta_both = json.loads(
        (proj_both / ".agents/plugins/sdlc-tickets/skills/manage-tickets/.sdlc-tickets-install.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta_both["source_commit"] == initial_sha
    assert meta_both["targets"] == ["agy", "codex"]
    assert str(src_installer) in meta_both["upgrade_command"]

    installed_script = proj_both / ".agents/skills/manage-tickets/scripts/tickets.py"

    # Fresh install reports up_to_date and no SessionStart/doctor update notice.
    chk_fresh = subprocess.run(
        [sys.executable, str(installed_script), "check-update"],
        cwd=proj_both,
        env=env(),
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(chk_fresh.stdout)["status"] == "up_to_date"

    hook_fresh = subprocess.run(
        [sys.executable, str(installed_script), "hook", "--runtime", "codex"],
        cwd=proj_both,
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "u-1"}),
        env=env(),
        text=True,
        capture_output=True,
        check=True,
    )
    assert "[Plugin update available]" not in json.loads(hook_fresh.stdout)["hookSpecificOutput"]["additionalContext"]

    # 2. Advance the plugin source repository by one commit.
    (src_repo / "README.md").write_text(
        (src_repo / "README.md").read_text(encoding="utf-8") + "\n<!-- release bump -->\n",
        encoding="utf-8",
    )
    commit_all(src_repo, "feat: upstream plugin improvement")
    new_sha = git(src_repo, "rev-parse", "HEAD")

    # check-update detects 1 commit behind.
    chk_behind = json.loads(
        subprocess.run(
            [sys.executable, str(installed_script), "check-update"],
            cwd=proj_both,
            env=env(),
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    )
    assert chk_behind["status"] == "outdated"
    assert chk_behind["behind_commits"] == 1
    assert chk_behind["installed_commit"] == initial_sha
    assert chk_behind["latest_commit"] == new_sha

    # Both Codex and Antigravity SessionStart hooks surface the upgrade banner (unbound & bound).
    hook_codex = json.loads(
        subprocess.run(
            [sys.executable, str(installed_script), "hook", "--runtime", "codex"],
            cwd=proj_both,
            input=json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "u-2"}),
            env=env(),
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    )
    codex_ctx = hook_codex["hookSpecificOutput"]["additionalContext"]
    assert "[Plugin update available]" in codex_ctx
    assert "1 commit(s) behind" in codex_ctx
    assert meta_both["upgrade_command"] in codex_ctx

    # Bound ticket session on Antigravity also surfaces the notice.
    subprocess.run(
        [
            sys.executable,
            str(installed_script),
            "new",
            "demo-ticket",
            "--title",
            "Demo",
            "--attach",
            "--session",
            "agy-conv-1",
        ],
        cwd=proj_both,
        env=env(),
        check=True,
        capture_output=True,
    )
    hook_agy = json.loads(
        subprocess.run(
            [sys.executable, str(installed_script), "hook", "--runtime", "antigravity"],
            cwd=proj_both,
            input=json.dumps(
                {
                    "hookEventName": "SessionStart",
                    "conversationId": "agy-conv-1",
                    "cwd": str(proj_both),
                }
            ),
            env=env(),
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    )
    agy_ctx = hook_agy["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[Plugin update available]" in agy_ctx
    assert "demo-ticket" in agy_ctx

    # SDLC_TICKETS_SKIP_UPDATE_CHECK=1 silences the notice.
    hook_silenced = json.loads(
        subprocess.run(
            [sys.executable, str(installed_script), "hook", "--runtime", "codex"],
            cwd=proj_both,
            input=json.dumps({"hook_event_name": "SessionStart", "source": "startup", "session_id": "u-3"}),
            env={**env(), "SDLC_TICKETS_SKIP_UPDATE_CHECK": "1"},
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    )
    assert "[Plugin update available]" not in hook_silenced["hookSpecificOutput"]["additionalContext"]

    # doctor reports a non-blocking plugin update warning.
    doc_behind = json.loads(
        subprocess.run(
            [sys.executable, str(installed_script), "doctor"],
            cwd=proj_both,
            env=env(),
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    )
    assert doc_behind["ok"] is True
    assert doc_behind["plugin_update"]["status"] == "outdated"
    assert any("sdlc-tickets" in w and "behind" in w for w in doc_behind["warnings"])

    # 3. --list-installs --json shows both registered repos outdated.
    listed = _run_installer("--list-installs", "--json", registry=reg_file, script=src_installer, cwd=src_repo)
    assert listed.returncode == 0, listed.stderr
    listed_data = json.loads(listed.stdout)
    by_proj = {item["project_dir"]: item for item in listed_data["installs"]}
    assert by_proj[str(proj_both.resolve())]["status"] == "outdated"
    assert by_proj[str(proj_both.resolve())]["behind_commits"] == 1
    assert by_proj[str(proj_codex.resolve())]["no_guard"] is True

    # 4. --upgrade-all --dry-run previews without modifying files.
    dry = _run_installer("--upgrade-all", "--dry-run", registry=reg_file, script=src_installer, cwd=src_repo)
    assert dry.returncode == 0, dry.stderr
    assert "[would-upgrade]" in dry.stdout
    meta_still_old = json.loads(
        (proj_both / ".agents/plugins/sdlc-tickets/skills/manage-tickets/.sdlc-tickets-install.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta_still_old["source_commit"] == initial_sha

    # 5. --upgrade-all updates both repos, preserves --no-guard, and clears update alerts.
    upg = _run_installer("--upgrade-all", registry=reg_file, script=src_installer, cwd=src_repo)
    assert upg.returncode == 0, upg.stderr + upg.stdout
    assert "upgraded=2" in upg.stdout

    chk_after = json.loads(
        subprocess.run(
            [sys.executable, str(installed_script), "check-update"],
            cwd=proj_both,
            env=env(),
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    )
    assert chk_after["status"] == "up_to_date"
    assert chk_after["installed_commit"] == new_sha

    codex_hooks_after = json.loads((proj_codex / ".codex/hooks.json").read_text(encoding="utf-8"))
    assert "PreToolUse" not in codex_hooks_after["hooks"]

    # 6. --discover finds legacy/unregistered repos, detects flags, and skips linked worktrees.
    linked_wt = workspace / "proj-both-wt"
    git(proj_both, "worktree", "add", "-q", str(linked_wt), "-b", "feat/wt")
    (proj_both / ".agents/plugins/sdlc-tickets/skills/manage-tickets/.sdlc-tickets-install.json").unlink()
    reg_file.unlink()

    disc = _run_installer("--discover", str(workspace), registry=reg_file, script=src_installer, cwd=src_repo)
    assert disc.returncode == 0, disc.stderr + disc.stdout
    assert "Discovered 2 project install(s)" in disc.stdout
    disc_reg = json.loads(reg_file.read_text(encoding="utf-8"))
    disc_map = {e["project_dir"]: e for e in disc_reg["installs"]}
    assert str(linked_wt.resolve()) not in disc_map
    assert disc_map[str(proj_both.resolve())]["targets"] == ["agy", "codex"]
    assert disc_map[str(proj_codex.resolve())]["targets"] == ["codex"]
    assert disc_map[str(proj_codex.resolve())]["no_guard"] is True

    # 7. --upgrade-all --prune removes deleted repos and --unregister removes remaining ones.
    git(proj_both, "worktree", "remove", "--force", str(linked_wt))
    shutil.rmtree(proj_codex)
    pruned = _run_installer("--upgrade-all", "--prune", registry=reg_file, script=src_installer, cwd=src_repo)
    assert pruned.returncode == 0, pruned.stderr + pruned.stdout
    assert "[pruned]" in pruned.stdout
    assert "missing=1" in pruned.stdout
    after_prune = json.loads(reg_file.read_text(encoding="utf-8"))
    assert len(after_prune["installs"]) == 1

    unreg = _run_installer("--unregister", str(proj_both), registry=reg_file, script=src_installer, cwd=src_repo)
    assert unreg.returncode == 0, unreg.stderr
    assert json.loads(reg_file.read_text(encoding="utf-8"))["installs"] == []
