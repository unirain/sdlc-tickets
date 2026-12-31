#!/usr/bin/env bash
set -euo pipefail

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
PLUGIN_NAME="sdlc-tickets"
REGISTRY_PATH="${SDLC_TICKETS_REGISTRY:-${XDG_CONFIG_HOME:-$HOME/.config}/sdlc-tickets/installs.json}"

usage() {
  cat <<'EOF'
Install, track, and batch-upgrade sdlc-tickets for Codex and/or Antigravity.

Usage:
  scripts/install.sh (--codex | --agy) [--codex] [--agy] --project <repo-path> [--no-hooks] [--no-guard] [--no-register]
  scripts/install.sh (--codex | --agy) [--codex] [--agy] --global [--no-hooks] [--no-guard] [--no-register]
  scripts/install.sh --list-installs [--json]
  scripts/install.sh --upgrade-all [--dry-run] [--force] [--prune]
  scripts/install.sh --discover <root-dir> [--dry-run]
  scripts/install.sh --unregister (<repo-path> | --global)

Targets (for install):
  --codex              Install for Codex:
                         --project: skills in <path>/.agents/skills/ + hooks in <path>/.codex/hooks.json
                         --global:  skills in ~/.agents/skills/ + hooks in ~/.codex/hooks.json
  --agy                Install for Antigravity:
                         --project: plugin in <path>/.agents/plugins/sdlc-tickets
                         --global:  plugin in ~/.gemini/config/plugins/sdlc-tickets

Scope (for install):
  --project <path>     Install into a single project/repository.
  --global             Install globally under $HOME (applies to all projects).

Install options:
  --no-hooks           With --codex, install skills only without updating hooks.json.
  --no-guard           With --codex, install SessionStart/PreCompact hooks without PreToolUse write guard.
  --no-register        Skip recording this installation in the local registry.

Registry & batch upgrade commands:
  --list-installs      Show all locally registered installations and whether they are behind this source repo.
  --upgrade-all        Upgrade all registered installations using their saved target/hook flags.
  --discover <dir>     Scan <dir> for existing sdlc-tickets project installs and add them to the local registry.
  --unregister <path>  Remove a project (or --global) entry from the local registry without deleting repo files.
  --dry-run            Preview --upgrade-all or --discover without writing any files.
  --force              With --upgrade-all, reinstall even entries already at the current source commit.
  --prune              With --upgrade-all, remove registry entries whose directories no longer exist.
  --json               With --list-installs, output machine-readable JSON.
  -h, --help           Show this message.

Notes:
  - Each install stamps .sdlc-tickets-install.json inside the installed manage-tickets skill so
    SessionStart hooks and `tickets.py doctor` / `tickets.py check-update` automatically detect
    when this source repository has newer commits.
  - Local registry defaults to ~/.config/sdlc-tickets/installs.json (override via SDLC_TICKETS_REGISTRY).
  - Passing both --agy and --codex with --project installs the plugin into
    .agents/plugins/sdlc-tickets and creates relative symlinks in .agents/skills/
    so skills are not duplicated.
  - Updating .codex/hooks.json merges sdlc-tickets entries in place and preserves
    existing hooks from other tools.
EOF
}

INSTALL_CODEX=0
INSTALL_AGY=0
PROJECT_DIR=""
GLOBAL=0
NO_HOOKS=0
NO_GUARD=0
NO_REGISTER=0
ACTION="install"
DISCOVER_DIR=""
UNREGISTER_TARGET=""
DRY_RUN=0
FORCE=0
PRUNE=0
AS_JSON=0

set_action() {
  local next="$1"
  if [[ "$ACTION" != "install" && "$ACTION" != "$next" ]]; then
    echo "error: cannot combine --$ACTION with --$next" >&2
    usage >&2
    exit 2
  fi
  ACTION="$next"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --codex)
      INSTALL_CODEX=1
      shift
      ;;
    --agy|--antigravity)
      INSTALL_AGY=1
      shift
      ;;
    --project)
      if [[ $# -lt 2 || -z "${2:-}" || "${2:-}" == --* ]]; then
        echo "error: --project requires a directory path" >&2
        usage >&2
        exit 2
      fi
      PROJECT_DIR="$2"
      shift 2
      ;;
    --global)
      GLOBAL=1
      shift
      ;;
    --no-hooks)
      NO_HOOKS=1
      shift
      ;;
    --no-guard)
      NO_GUARD=1
      shift
      ;;
    --no-register)
      NO_REGISTER=1
      shift
      ;;
    --list-installs)
      set_action "list-installs"
      shift
      ;;
    --upgrade-all)
      set_action "upgrade-all"
      shift
      ;;
    --discover)
      set_action "discover"
      if [[ $# -lt 2 || -z "${2:-}" || "${2:-}" == --* ]]; then
        echo "error: --discover requires a directory path" >&2
        usage >&2
        exit 2
      fi
      DISCOVER_DIR="$2"
      shift 2
      ;;
    --unregister)
      set_action "unregister"
      if [[ $# -ge 2 && -n "${2:-}" && "${2:-}" != --* ]]; then
        UNREGISTER_TARGET="$2"
        shift 2
      else
        shift
      fi
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    --prune)
      PRUNE=1
      shift
      ;;
    --json)
      AS_JSON=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

run_registry_action() {
  python3 - "$ACTION" "$SOURCE_DIR" "$REGISTRY_PATH" "$DISCOVER_DIR" "$UNREGISTER_TARGET" "$GLOBAL" "$DRY_RUN" "$FORCE" "$PRUNE" "$AS_JSON" <<'PY'
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

(
    action,
    source_dir_str,
    registry_path_str,
    discover_dir_str,
    unregister_target,
    global_flag,
    dry_run_flag,
    force_flag,
    prune_flag,
    as_json_flag,
) = sys.argv[1:11]

source_dir = Path(source_dir_str).resolve()
registry_path = Path(registry_path_str).expanduser()
is_global = global_flag == "1"
dry_run = dry_run_flag == "1"
force = force_flag == "1"
prune = prune_flag == "1"
as_json = as_json_flag == "1"
install_script = source_dir / "scripts" / "install.sh"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_out(repo: Path, *args: str) -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


def source_info() -> dict:
    commit = git_out(source_dir, "rev-parse", "HEAD")
    dirty = bool(git_out(source_dir, "status", "--porcelain")) if commit else False
    version = ""
    plugin_json = source_dir / "plugin.json"
    if plugin_json.is_file():
        try:
            version = str(json.loads(plugin_json.read_text(encoding="utf-8")).get("version") or "")
        except Exception:
            version = ""
    return {
        "source_repo": str(source_dir),
        "commit": commit,
        "short_commit": commit[:7] if commit else "",
        "dirty": dirty,
        "version": version,
    }


def load_registry() -> dict:
    if not registry_path.is_file():
        return {"schema_version": 1, "installs": []}
    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"error: invalid registry JSON ({registry_path}): {exc}\n")
        sys.exit(1)
    if not isinstance(data, dict) or not isinstance(data.get("installs"), list):
        return {"schema_version": 1, "installs": []}
    return data


def save_registry(data: dict) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = registry_path.with_name(f".{registry_path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, registry_path)


def entry_exists(entry: dict) -> bool:
    if entry.get("scope") == "global":
        home = Path(entry.get("home_dir") or Path.home()).expanduser()
        return home.is_dir()
    p = entry.get("project_dir")
    return bool(p) and Path(p).is_dir()


def installed_meta_for(entry: dict) -> dict | None:
    targets = entry.get("targets") or []
    candidates: list[Path] = []
    if entry.get("scope") == "global":
        home = Path(entry.get("home_dir") or Path.home()).expanduser()
        if "agy" in targets:
            candidates.append(home / ".gemini/config/plugins/sdlc-tickets/skills/manage-tickets/.sdlc-tickets-install.json")
        if "codex" in targets:
            candidates.append(home / ".agents/skills/manage-tickets/.sdlc-tickets-install.json")
    else:
        proj = Path(entry.get("project_dir") or "")
        if "agy" in targets:
            candidates.append(proj / ".agents/plugins/sdlc-tickets/skills/manage-tickets/.sdlc-tickets-install.json")
        if "codex" in targets:
            candidates.append(proj / ".agents/skills/manage-tickets/.sdlc-tickets-install.json")
    for cand in candidates:
        if cand.is_file():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
            except Exception:
                pass
    return None


def compare_entry(entry: dict, src: dict) -> dict:
    exists = entry_exists(entry)
    meta = installed_meta_for(entry) if exists else None
    installed_commit = str((meta or {}).get("source_commit") or entry.get("source_commit") or "")
    installed_version = str((meta or {}).get("version") or entry.get("version") or "")
    latest_commit = src["commit"]
    behind = None
    if not exists:
        status = "missing"
    elif latest_commit and installed_commit:
        if installed_commit == latest_commit:
            status = "up_to_date"
            behind = 0
        else:
            cnt = git_out(source_dir, "rev-list", "--count", f"{installed_commit}..HEAD")
            behind = int(cnt) if cnt.isdigit() else None
            ahead_cnt = git_out(source_dir, "rev-list", "--count", f"HEAD..{installed_commit}")
            ahead = int(ahead_cnt) if ahead_cnt.isdigit() else 0
            status = "ahead" if behind == 0 and ahead > 0 else "outdated"
    elif latest_commit and not installed_commit:
        status = "outdated"
    elif src["version"] and installed_version and src["version"] != installed_version:
        status = "outdated"
    else:
        status = "up_to_date"
    return {
        **entry,
        "exists": exists,
        "installed_commit": installed_commit,
        "installed_short_commit": installed_commit[:7] if installed_commit else "-",
        "latest_commit": latest_commit,
        "latest_short_commit": src["short_commit"] or "-",
        "installed_version": installed_version,
        "latest_version": src["version"],
        "behind_commits": behind,
        "status": status,
    }


def build_install_argv(entry: dict) -> list[str]:
    argv = ["bash", str(install_script)]
    targets = entry.get("targets") or []
    if "agy" in targets:
        argv.append("--agy")
    if "codex" in targets:
        argv.append("--codex")
    if entry.get("scope") == "global":
        argv.append("--global")
    else:
        argv.extend(["--project", str(entry["project_dir"])])
    if entry.get("no_hooks"):
        argv.append("--no-hooks")
    if entry.get("no_guard"):
        argv.append("--no-guard")
    return argv


src = source_info()

if action == "list-installs":
    reg = load_registry()
    rows = [compare_entry(e, src) for e in reg["installs"]]
    if as_json:
        print(
            json.dumps(
                {
                    "registry": str(registry_path),
                    "source": src,
                    "installs": rows,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        sys.exit(0)
    if not rows:
        print(f"No registered installations in {registry_path}.")
        print("Tip: install into a project or run --discover <workspace-root> to register existing installs.")
        sys.exit(0)
    print(f"Registry: {registry_path}")
    print(f"Source:   {src['source_repo']} ({src['short_commit'] or src['version'] or 'unknown'}{' dirty' if src['dirty'] else ''})")
    print("")
    for r in rows:
        label = r["status"]
        if r["status"] == "outdated":
            if r["behind_commits"] is not None:
                label = f"outdated ({r['behind_commits']} behind)"
            elif not r["installed_commit"]:
                label = "outdated (untracked)"
        loc = f"global ({r.get('home_dir') or Path.home()})" if r.get("scope") == "global" else str(r.get("project_dir"))
        flags = ",".join(r.get("targets") or [])
        opts = []
        if r.get("no_hooks"):
            opts.append("no-hooks")
        if r.get("no_guard"):
            opts.append("no-guard")
        opt_s = f" [{','.join(opts)}]" if opts else ""
        print(f"- [{label}] {loc}  targets={flags}{opt_s}  commit={r['installed_short_commit']} -> {r['latest_short_commit']}")
    sys.exit(0)

if action == "unregister":
    reg = load_registry()
    before = len(reg["installs"])
    if is_global:
        home_real = str(Path.home().resolve())
        kept = [
            e
            for e in reg["installs"]
            if not (e.get("scope") == "global" and str(Path(e.get("home_dir") or Path.home()).expanduser().resolve()) == home_real)
        ]
    else:
        if not unregister_target:
            sys.stderr.write("error: --unregister requires <repo-path> or --global\n")
            sys.exit(2)
        target_p = Path(unregister_target).expanduser()
        target_norm = str(target_p.resolve()) if target_p.exists() else os.path.abspath(str(target_p))
        kept = [
            e
            for e in reg["installs"]
            if not (
                e.get("scope") == "project"
                and (
                    e.get("project_dir") == target_norm
                    or e.get("project_dir") == unregister_target
                )
            )
        ]
    removed = before - len(kept)
    reg["installs"] = kept
    save_registry(reg)
    print(f"Removed {removed} entry(s) from {registry_path}.")
    sys.exit(0)

if action == "discover":
    root = Path(discover_dir_str).expanduser()
    if not root.is_dir():
        sys.stderr.write(f"error: discover directory does not exist: {discover_dir_str}\n")
        sys.exit(2)
    root_real = root.resolve()
    skip_dirs = {
        ".git",
        ".agents",
        ".codex",
        ".venv",
        "venv",
        "node_modules",
        "target",
        "dist",
        "build",
        "__pycache__",
        ".cache",
        "uv-cache",
        ".tox",
        ".pytest_cache",
        ".mypy_cache",
        ".archify",
    }
    found: list[dict] = []
    max_depth = 5
    root_parts = len(root_real.parts)
    for dirpath, dirnames, _ in os.walk(root_real):
        cur = Path(dirpath)
        depth = len(cur.parts) - root_parts
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".tmp")]
        if cur.resolve() == source_dir:
            dirnames[:] = []
            continue
        # Skip linked git worktrees (.git is a file) so only main repo checkouts are registered.
        git_entry = cur / ".git"
        if git_entry.is_file():
            dirnames[:] = []
            continue
        has_agy = (cur / ".agents/plugins/sdlc-tickets/plugin.json").is_file()
        has_codex = (cur / ".agents/skills/manage-tickets/SKILL.md").is_file()
        if has_agy or has_codex:
            targets = []
            if has_agy:
                targets.append("agy")
            if has_codex:
                targets.append("codex")
            no_hooks = False
            no_guard = False
            if has_codex:
                hooks_file = cur / ".codex/hooks.json"
                if hooks_file.is_file():
                    hooks_text = hooks_file.read_text(encoding="utf-8", errors="ignore")
                    if "manage-tickets/scripts/tickets.py" not in hooks_text:
                        no_hooks = True
                    elif "pretool_guard.py" not in hooks_text:
                        no_guard = True
                else:
                    no_hooks = True
            cur_real = str(cur.resolve())
            entry_stub = {
                "key": f"project:{cur_real}",
                "scope": "project",
                "project_dir": cur_real,
                "targets": targets,
                "no_hooks": no_hooks,
                "no_guard": no_guard,
                "source_repo": str(source_dir),
                "source_commit": "",
                "version": "",
                "installed_at": utc_now(),
            }
            meta = installed_meta_for(entry_stub)
            if meta:
                entry_stub["source_commit"] = str(meta.get("source_commit") or "")
                entry_stub["version"] = str(meta.get("version") or "")
                entry_stub["installed_at"] = str(meta.get("installed_at") or entry_stub["installed_at"])
            found.append(entry_stub)
            dirnames[:] = []
            continue
        if depth >= max_depth:
            dirnames[:] = []

    reg = load_registry()
    by_key = {e.get("key"): e for e in reg["installs"] if isinstance(e, dict) and e.get("key")}
    added = 0
    updated = 0
    for item in found:
        if item["key"] in by_key:
            updated += 1
        else:
            added += 1
        by_key[item["key"]] = item
        flags = ",".join(item["targets"])
        tag = "[would-register]" if dry_run else "[registered]"
        print(f"{tag} {item['project_dir']}  targets={flags}  commit={item['source_commit'][:7] or '-'}")

    if not dry_run:
        reg["installs"] = sorted(by_key.values(), key=lambda x: x.get("key", ""))
        save_registry(reg)
    print(f"Discovered {len(found)} project install(s) ({added} new, {updated} refreshed){' [dry-run]' if dry_run else ''}.")
    sys.exit(0)

if action == "upgrade-all":
    reg = load_registry()
    if not reg["installs"]:
        print(f"No registered installations in {registry_path}.")
        sys.exit(0)
    upgraded = 0
    skipped = 0
    missing = 0
    failed = 0
    kept_entries: list[dict] = []
    for entry in reg["installs"]:
        info = compare_entry(entry, src)
        loc = f"global ({entry.get('home_dir') or Path.home()})" if entry.get("scope") == "global" else str(entry.get("project_dir"))
        if not info["exists"]:
            missing += 1
            if prune and not dry_run:
                print(f"[pruned] {loc} (directory no longer exists)")
                continue
            print(f"[missing] {loc} (directory no longer exists; re-run with --prune to remove)")
            kept_entries.append(entry)
            continue
        kept_entries.append(entry)
        needs_upgrade = force or src["dirty"] or info["status"] == "outdated"
        if not needs_upgrade:
            skipped += 1
            print(f"[up-to-date] {loc} ({info['installed_short_commit']})")
            continue
        argv = build_install_argv(entry)
        cmd_str = " ".join(shlex.quote(a) for a in argv)
        if dry_run:
            upgraded += 1
            print(f"[would-upgrade] {loc} ({info['installed_short_commit']} -> {info['latest_short_commit']}): {cmd_str}")
            continue
        run_env = os.environ.copy()
        run_env["SDLC_TICKETS_REGISTRY"] = str(registry_path)
        if entry.get("scope") == "global" and entry.get("home_dir"):
            run_env["HOME"] = str(entry["home_dir"])
        res = subprocess.run(argv, cwd=source_dir, env=run_env, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            failed += 1
            sys.stderr.write(f"[failed] {loc}: {res.stderr.strip() or res.stdout.strip()}\n")
            continue
        upgraded += 1
        extra = ""
        if entry.get("scope") == "project":
            proj = Path(entry["project_dir"])
            if (proj / ".git").exists():
                diff_lines = [
                    line
                    for line in git_out(proj, "status", "--short", "--", ".agents", ".codex").splitlines()
                    if line.strip()
                ]
                if diff_lines:
                    extra = f"  (git changes in .agents/.codex: {len(diff_lines)} path(s))"
        print(f"[upgraded] {loc} ({info['installed_short_commit']} -> {info['latest_short_commit']}){extra}")

    if prune and not dry_run and missing > 0:
        fresh_reg = load_registry()
        missing_keys = {e.get("key") for e in reg["installs"] if not entry_exists(e)}
        fresh_reg["installs"] = [e for e in fresh_reg["installs"] if e.get("key") not in missing_keys]
        save_registry(fresh_reg)

    print(
        f"Summary: upgraded={upgraded}, up_to_date={skipped}, missing={missing}, failed={failed}"
        + (" [dry-run]" if dry_run else "")
    )
    sys.exit(1 if failed else 0)
PY
}

if [[ "$ACTION" != "install" ]]; then
  run_registry_action
  exit $?
fi

if [[ "$INSTALL_CODEX" -eq 0 && "$INSTALL_AGY" -eq 0 ]]; then
  echo "error: specify at least one target: --codex and/or --agy" >&2
  usage >&2
  exit 2
fi

if [[ "$GLOBAL" -eq 1 && -n "$PROJECT_DIR" ]]; then
  echo "error: pass either --project <path> or --global, not both" >&2
  usage >&2
  exit 2
fi

if [[ "$GLOBAL" -eq 0 && -z "$PROJECT_DIR" ]]; then
  echo "error: specify --project <repo-path> or --global" >&2
  usage >&2
  exit 2
fi

if [[ "$GLOBAL" -eq 0 && ! -d "$PROJECT_DIR" ]]; then
  echo "error: project directory does not exist: $PROJECT_DIR" >&2
  exit 2
fi

copy_plugin() {
  local dest="$1"
  rm -rf "$dest"
  mkdir -p "$dest"
  cp "$SOURCE_DIR/plugin.json" "$dest/plugin.json"
  cp "$SOURCE_DIR/hooks.json" "$dest/hooks.json"
  cp -R "$SOURCE_DIR/.claude-plugin" "$dest/.claude-plugin"
  cp -R "$SOURCE_DIR/hooks" "$dest/hooks"
  cp -R "$SOURCE_DIR/rules" "$dest/rules"
  if [[ -d "$SOURCE_DIR/agents" ]]; then
    cp -R "$SOURCE_DIR/agents" "$dest/agents"
  fi
  cp -R "$SOURCE_DIR/skills" "$dest/skills"
  find "$dest" -name "__pycache__" -type d -exec rm -rf {} +
  find "$dest" -name "*.pyc" -delete
}

install_codex_skills() {
  local skills_root="$1"
  local symlink_rel_base="${2:-}"
  mkdir -p "$skills_root"
  for skill_dir in "$SOURCE_DIR"/skills/*; do
    [[ -d "$skill_dir" && -f "$skill_dir/SKILL.md" ]] || continue
    local skill_name
    skill_name="$(basename "$skill_dir")"
    local dest="$skills_root/$skill_name"
    rm -rf "$dest"
    if [[ -n "$symlink_rel_base" ]]; then
      ln -s "$symlink_rel_base/$skill_name" "$dest"
    else
      cp -R "$skill_dir" "$dest"
      find "$dest" -name "__pycache__" -type d -exec rm -rf {} +
      find "$dest" -name "*.pyc" -delete
    fi
  done
}

merge_codex_hooks() {
  local hooks_file="$1"
  local script_expr="$2"
  local guard_expr="$3"
  local include_guard="$4"
  mkdir -p "$(dirname "$hooks_file")"
  python3 - "$SOURCE_DIR/codex/hooks.json.template" "$hooks_file" "$script_expr" "$guard_expr" "$include_guard" <<'PY'
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

template_path = Path(sys.argv[1])
hooks_path = Path(sys.argv[2])
script_expr = sys.argv[3]
guard_expr = sys.argv[4]
include_guard = sys.argv[5] == "1"

rendered_text = (
    template_path.read_text(encoding="utf-8")
    .replace("__TICKETS_SCRIPT__", script_expr)
    .replace("__GUARD_SCRIPT__", guard_expr)
)
rendered = json.loads(rendered_text)
if not include_guard and isinstance(rendered.get("hooks"), dict):
    rendered["hooks"].pop("PreToolUse", None)


def is_sdlc_tickets_hook(hook_obj: object) -> bool:
    return (
        isinstance(hook_obj, dict)
        and isinstance(hook_obj.get("command"), str)
        and (
            "manage-tickets/scripts/tickets.py" in hook_obj["command"]
            or "implementation-check/scripts/pretool_guard.py" in hook_obj["command"]
        )
    )


if hooks_path.exists():
    try:
        existing = json.loads(hooks_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"error: existing hooks file is not valid JSON ({hooks_path}): {exc}\n")
        sys.exit(1)
    if not isinstance(existing, dict):
        sys.stderr.write(f"error: existing hooks file must contain a JSON object ({hooks_path})\n")
        sys.exit(1)
    hooks_map = existing.get("hooks")
    if hooks_map is None:
        hooks_map = {}
        existing["hooks"] = hooks_map
    if not isinstance(hooks_map, dict):
        sys.stderr.write(f"error: 'hooks' in {hooks_path} must be a JSON object\n")
        sys.exit(1)

    events_to_clean = set(rendered.get("hooks", {}).keys()) | {"PreToolUse"}
    for event_name in sorted(events_to_clean):
        template_entries = rendered.get("hooks", {}).get(event_name, [])
        if event_name not in hooks_map and not template_entries:
            continue
        current_entries = hooks_map.get(event_name, [])
        if not isinstance(current_entries, list):
            sys.stderr.write(f"error: hooks.{event_name} in {hooks_path} must be a JSON list\n")
            sys.exit(1)
        filtered = []
        for entry in current_entries:
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                sub_hooks = entry["hooks"]
                kept = [h for h in sub_hooks if not is_sdlc_tickets_hook(h)]
                if len(kept) == len(sub_hooks):
                    filtered.append(entry)
                elif kept:
                    filtered.append({**entry, "hooks": kept})
            else:
                filtered.append(entry)
        filtered.extend(template_entries)
        if filtered:
            hooks_map[event_name] = filtered
        else:
            hooks_map.pop(event_name, None)
    output = existing
else:
    output = rendered

tmp_path = hooks_path.with_name(f".{hooks_path.name}.tmp.{os.getpid()}")
tmp_path.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
os.replace(tmp_path, hooks_path)
PY
}

record_install_metadata() {
  local meta_file="$1"
  local scope="$2"
  local project_abs="$3"
  local targets_csv="$4"
  local no_hooks="$5"
  local no_guard="$6"
  local should_register="$7"
  python3 - "$SOURCE_DIR" "$REGISTRY_PATH" "$meta_file" "$scope" "$project_abs" "$targets_csv" "$no_hooks" "$no_guard" "$should_register" <<'PY'
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

(
    source_dir_str,
    registry_path_str,
    meta_file_str,
    scope,
    project_abs,
    targets_csv,
    no_hooks_flag,
    no_guard_flag,
    should_register_flag,
) = sys.argv[1:10]

source_dir = Path(source_dir_str).resolve()
registry_path = Path(registry_path_str).expanduser()
meta_file = Path(meta_file_str)
targets = [t for t in targets_csv.split(",") if t]
no_hooks = no_hooks_flag == "1"
no_guard = no_guard_flag == "1"
should_register = should_register_flag == "1"


def git_out(repo: Path, *args: str) -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


commit = git_out(source_dir, "rev-parse", "HEAD")
dirty = bool(git_out(source_dir, "status", "--porcelain")) if commit else False
version = ""
repository = ""
plugin_json = source_dir / "plugin.json"
if plugin_json.is_file():
    try:
        manifest = json.loads(plugin_json.read_text(encoding="utf-8"))
        version = str(manifest.get("version") or "")
        repository = str(manifest.get("repository") or "")
    except Exception:
        pass

now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
cmd_parts = [str(source_dir / "scripts" / "install.sh")]
if "agy" in targets:
    cmd_parts.append("--agy")
if "codex" in targets:
    cmd_parts.append("--codex")
if scope == "global":
    cmd_parts.append("--global")
else:
    cmd_parts.extend(["--project", project_abs])
if no_hooks:
    cmd_parts.append("--no-hooks")
if no_guard:
    cmd_parts.append("--no-guard")
upgrade_command = " ".join(shlex.quote(p) for p in cmd_parts)

metadata = {
    "schema_version": 1,
    "plugin": "sdlc-tickets",
    "version": version,
    "repository": repository,
    "source_repo": str(source_dir),
    "source_commit": commit,
    "source_short_commit": commit[:7] if commit else "",
    "source_dirty": dirty,
    "installed_at": now,
    "scope": scope,
    "project_dir": project_abs if scope == "project" else None,
    "targets": targets,
    "no_hooks": no_hooks,
    "no_guard": no_guard,
    "upgrade_command": upgrade_command,
}

meta_file.parent.mkdir(parents=True, exist_ok=True)
tmp_meta = meta_file.with_name(f".{meta_file.name}.tmp.{os.getpid()}")
tmp_meta.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
os.replace(tmp_meta, meta_file)

if should_register:
    reg = {"schema_version": 1, "installs": []}
    if registry_path.is_file():
        try:
            loaded = json.loads(registry_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("installs"), list):
                reg = loaded
        except Exception:
            pass
    if scope == "global":
        home_real = str(Path.home().resolve())
        key = f"global:{home_real}:{','.join(targets)}"
    else:
        key = f"project:{project_abs}"
    entry = {
        "key": key,
        "scope": scope,
        "project_dir": project_abs if scope == "project" else None,
        "home_dir": str(Path.home().resolve()) if scope == "global" else None,
        "targets": targets,
        "no_hooks": no_hooks,
        "no_guard": no_guard,
        "source_repo": str(source_dir),
        "source_commit": commit,
        "version": version,
        "installed_at": now,
    }
    by_key = {e.get("key"): e for e in reg["installs"] if isinstance(e, dict) and e.get("key")}
    by_key[key] = entry
    reg["installs"] = sorted(by_key.values(), key=lambda x: x.get("key", ""))
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_reg = registry_path.with_name(f".{registry_path.name}.tmp.{os.getpid()}")
    tmp_reg.write_text(json.dumps(reg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_reg, registry_path)
PY
}

SHOULD_REGISTER=$((1 - NO_REGISTER))

if [[ "$GLOBAL" -eq 1 ]]; then
  if [[ "$INSTALL_AGY" -eq 1 ]]; then
    AGY_TARGET="$HOME/.gemini/config/plugins/$PLUGIN_NAME"
    copy_plugin "$AGY_TARGET"
    record_install_metadata \
      "$AGY_TARGET/skills/manage-tickets/.sdlc-tickets-install.json" \
      "global" "" "agy" "0" "0" "$SHOULD_REGISTER"
    echo "Installed global Antigravity plugin: $AGY_TARGET"
  fi
  if [[ "$INSTALL_CODEX" -eq 1 ]]; then
    CODEX_SKILLS="$HOME/.agents/skills"
    install_codex_skills "$CODEX_SKILLS" ""
    if [[ "$NO_HOOKS" -eq 0 ]]; then
      SCRIPT_EXPR='$HOME/.agents/skills/manage-tickets/scripts/tickets.py'
      GUARD_EXPR='$HOME/.agents/skills/implementation-check/scripts/pretool_guard.py'
      INCLUDE_GUARD=$((1 - NO_GUARD))
      merge_codex_hooks "$HOME/.codex/hooks.json" "$SCRIPT_EXPR" "$GUARD_EXPR" "$INCLUDE_GUARD"
      echo "Updated global Codex hooks: $HOME/.codex/hooks.json"
    fi
    record_install_metadata \
      "$CODEX_SKILLS/manage-tickets/.sdlc-tickets-install.json" \
      "global" "" "codex" "$NO_HOOKS" "$NO_GUARD" "$SHOULD_REGISTER"
    echo "Installed global Codex skills: $CODEX_SKILLS"
  fi
  exit 0
fi

PROJECT_ABS="$(cd "$PROJECT_DIR" && pwd -P)"
PROJECT_TARGETS=""
if [[ "$INSTALL_AGY" -eq 1 ]]; then
  PROJECT_TARGETS="agy"
fi
if [[ "$INSTALL_CODEX" -eq 1 ]]; then
  PROJECT_TARGETS="${PROJECT_TARGETS:+$PROJECT_TARGETS,}codex"
fi

if [[ "$INSTALL_AGY" -eq 1 ]]; then
  AGY_TARGET="$PROJECT_ABS/.agents/plugins/$PLUGIN_NAME"
  copy_plugin "$AGY_TARGET"
  echo "Installed project Antigravity plugin: $AGY_TARGET"
fi

if [[ "$INSTALL_CODEX" -eq 1 ]]; then
  CODEX_SKILLS="$PROJECT_ABS/.agents/skills"
  if [[ "$INSTALL_AGY" -eq 1 ]]; then
    install_codex_skills "$CODEX_SKILLS" "../plugins/$PLUGIN_NAME/skills"
    echo "Linked project Codex skills: $CODEX_SKILLS -> ../plugins/$PLUGIN_NAME/skills"
  else
    install_codex_skills "$CODEX_SKILLS" ""
    echo "Installed project Codex skills: $CODEX_SKILLS"
  fi
  if [[ "$NO_HOOKS" -eq 0 ]]; then
    SCRIPT_EXPR='$(git rev-parse --show-toplevel)/.agents/skills/manage-tickets/scripts/tickets.py'
    GUARD_EXPR='$(git rev-parse --show-toplevel)/.agents/skills/implementation-check/scripts/pretool_guard.py'
    INCLUDE_GUARD=$((1 - NO_GUARD))
    merge_codex_hooks "$PROJECT_ABS/.codex/hooks.json" "$SCRIPT_EXPR" "$GUARD_EXPR" "$INCLUDE_GUARD"
    echo "Updated project Codex hooks: $PROJECT_ABS/.codex/hooks.json"
  fi
fi

if [[ "$INSTALL_AGY" -eq 1 ]]; then
  record_install_metadata \
    "$PROJECT_ABS/.agents/plugins/$PLUGIN_NAME/skills/manage-tickets/.sdlc-tickets-install.json" \
    "project" "$PROJECT_ABS" "$PROJECT_TARGETS" "$NO_HOOKS" "$NO_GUARD" "$SHOULD_REGISTER"
else
  record_install_metadata \
    "$PROJECT_ABS/.agents/skills/manage-tickets/.sdlc-tickets-install.json" \
    "project" "$PROJECT_ABS" "$PROJECT_TARGETS" "$NO_HOOKS" "$NO_GUARD" "$SHOULD_REGISTER"
fi
