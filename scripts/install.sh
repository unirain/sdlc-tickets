#!/usr/bin/env bash
set -euo pipefail

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN_NAME="sdlc-tickets"

usage() {
  cat <<'EOF'
Install sdlc-tickets for Codex and/or Antigravity, per project or globally.

Usage:
  scripts/install.sh (--codex | --agy) [--codex] [--agy] --project <repo-path> [--no-hooks] [--no-guard]
  scripts/install.sh (--codex | --agy) [--codex] [--agy] --global [--no-hooks] [--no-guard]

Targets (choose at least one):
  --codex              Install for Codex:
                         --project: skills in <path>/.agents/skills/ + hooks in <path>/.codex/hooks.json
                         --global:  skills in ~/.agents/skills/ + hooks in ~/.codex/hooks.json
  --agy                Install for Antigravity:
                         --project: plugin in <path>/.agents/plugins/sdlc-tickets
                         --global:  plugin in ~/.gemini/config/plugins/sdlc-tickets

Scope (choose one):
  --project <path>     Install into a single project/repository.
  --global             Install globally under $HOME (applies to all projects).

Options:
  --no-hooks           With --codex, install skills only without updating hooks.json.
  --no-guard           With --codex, install SessionStart/PreCompact hooks without PreToolUse write guard.
  -h, --help           Show this message.

Notes:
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

if [[ "$INSTALL_CODEX" -eq 0 && "$INSTALL_AGY" -eq 0 ]]; then
  echo "error: specify at least one target: --codex and/or --agy" >&2
  usage >&2
  exit 2
fi

if [[ "$GLOBAL" -eq 1 && -n "$PROJECT_DIR" ]]; then
  echo "error: pass either --project <path> or --global, not both" >&2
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

if [[ "$GLOBAL" -eq 1 ]]; then
  if [[ "$INSTALL_AGY" -eq 1 ]]; then
    AGY_TARGET="$HOME/.gemini/config/plugins/$PLUGIN_NAME"
    copy_plugin "$AGY_TARGET"
    echo "Installed global Antigravity plugin: $AGY_TARGET"
  fi
  if [[ "$INSTALL_CODEX" -eq 1 ]]; then
    CODEX_SKILLS="$HOME/.agents/skills"
    install_codex_skills "$CODEX_SKILLS" ""
    echo "Installed global Codex skills: $CODEX_SKILLS"
    if [[ "$NO_HOOKS" -eq 0 ]]; then
      SCRIPT_EXPR='$HOME/.agents/skills/manage-tickets/scripts/tickets.py'
      GUARD_EXPR='$HOME/.agents/skills/implementation-check/scripts/pretool_guard.py'
      INCLUDE_GUARD=$((1 - NO_GUARD))
      merge_codex_hooks "$HOME/.codex/hooks.json" "$SCRIPT_EXPR" "$GUARD_EXPR" "$INCLUDE_GUARD"
      echo "Updated global Codex hooks: $HOME/.codex/hooks.json"
    fi
  fi
  exit 0
fi

PROJECT_ABS="$(cd "$PROJECT_DIR" && pwd)"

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
