#!/usr/bin/env python3
"""Perform deterministic structural checks on an intent.md.

This complements, but never replaces, semantic review or human approval.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


REQUIRED = {
    "project": [
        "Purpose and Trigger",
        "Target Users and Stakeholders",
        "Current State and Evidence",
        "Desired Outcome",
        "Scope",
        "Non-Goals and Must Remain Unchanged",
        "Success Measures",
        "Constraints and Guardrails",
        "Dependencies",
        "Assumptions",
        "Risks and Failure Consequences",
        "Open Questions",
        "Human Approval",
    ],
    "feature": [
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
    ],
    "improvement": [
        "Context and Evidence",
        "Affected Users or System Area",
        "Current Experience and Baseline",
        "Problem or Limitation",
        "Desired Improvement",
        "Scope",
        "Non-Goals and Must Remain Unchanged",
        "Success and Acceptance",
        "Regression Boundary",
        "Constraints and Guardrails",
        "Dependencies and Assumptions",
        "Open Questions",
        "Human Approval",
    ],
    "bug": [
        "Problem and Impact",
        "Observed Behavior",
        "Expected Behavior",
        "Reproduction",
        "Environment",
        "Evidence",
        "Workaround and Risk",
        "Scope and Must Remain Unchanged",
        "Acceptance and Regression Boundary",
        "Constraints, Dependencies, and Assumptions",
        "Open Questions",
        "Human Approval",
    ],
}

KNOWN_BRACKET_TAGS = {
    "observed", "reported", "proposed", "assumed", "verified", "inferred",
    "blocker", "important", "nit", "pass", "fail", "ok", "yes", "no", "n/a",
    "done", "open", "closed", "pending", "approved", "draft", "info", "warn",
    "warning", "error", "note", "tip", "optional", "required",
    "已观察", "已验证", "待验证", "假设", "提案", "阻塞", "重要", "建议",
}
EXPLICIT_MARKER_RE = re.compile(r"\b(?:TBD|TODO|FIXME|PLACEHOLDER)\b|待补充|待定", re.I)
ANGLE_PLACEHOLDER_RE = re.compile(
    r"<\s*(?:TBD|TODO|FIXME|PLACEHOLDER|insert\b[^>]*|fill\b[^>]*|your\b[^>]*)\s*>",
    re.I,
)
BRACKET_SPAN_RE = re.compile(r"(?<!\w)\[([^\]\n]+)\](?!\s*[\(\[:])")


def strip_markdown_code_and_links(line: str) -> str:
    cleaned = re.sub(r"`[^`]*`", "CODE", line)
    cleaned = re.sub(r"!?\[[^\]\n]*\]\([^)\n]*\)", "", cleaned)
    cleaned = re.sub(r"!?\[[^\]\n]*\]\[[^\]\n]*\]", "", cleaned)
    cleaned = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+\[[ xX]\]\s*", "- ", cleaned)
    return cleaned


def is_placeholder_bracket(inner: str) -> bool:
    text = inner.strip()
    if not text:
        return False
    if text.lower() in KNOWN_BRACKET_TAGS:
        return False
    if re.fullmatch(r"[\d\s,.:-]+", text):
        return False
    if re.fullmatch(r"""(?:['"][^'"]*['"]\s*,?\s*)+""", text):
        return False
    if re.fullmatch(r"[a-zA-Z0-9_^\\-]+-[a-zA-Z0-9_\\-]+", text):
        return False
    return True


def line_has_unresolved_marker(line: str) -> bool:
    cleaned = strip_markdown_code_and_links(line)
    if EXPLICIT_MARKER_RE.search(cleaned) or ANGLE_PLACEHOLDER_RE.search(cleaned):
        return True
    return any(is_placeholder_bracket(m.group(1)) for m in BRACKET_SPAN_RE.finditer(cleaned))


def find_unresolved_markers(text: str) -> list[dict[str, object]]:
    unresolved: list[dict[str, object]] = []
    in_fence = False
    fence_char = ""
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            continue
        if in_fence:
            continue
        if line_has_unresolved_marker(line):
            unresolved.append({"line": line_number, "text": line.strip()[:160]})
    return unresolved


def parse_sections(text: str) -> dict[str, str]:
    matches = list(re.finditer(r"^##\s+(.+?)\s*$", text, re.MULTILINE))
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[match.group(1).strip()] = text[start:end].strip()
    return sections


def detect_type(text: str) -> str | None:
    match = re.search(r"^Type:\s*(Project|Product|Feature|Improvement|Bug)\s*$", text, re.I | re.M)
    if not match:
        return None
    value = match.group(1).lower()
    return "project" if value == "product" else value


def meaningful(content: str) -> bool:
    if not content:
        return False
    stripped = re.sub(r"[-*#:\s]", "", content)
    if not stripped:
        return False
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if len(lines) == 1 and re.fullmatch(
        r"(?:[-*]\s+)?(?:\[[^\]\n]+\]|TBD|TODO|FIXME|PLACEHOLDER|待补充|待定)",
        lines[0],
        re.I,
    ):
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--type", choices=sorted(REQUIRED))
    args = parser.parse_args()

    raw_bytes = args.path.read_bytes()
    text = raw_bytes.decode("utf-8")
    artifact_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    work_type = args.type or detect_type(text)
    if not work_type:
        print(json.dumps({"error": "Could not detect intent type; pass --type."}, indent=2))
        return 2

    sections = parse_sections(text)
    required = REQUIRED[work_type]
    missing = [heading for heading in required if heading not in sections]
    empty = [heading for heading in required if heading in sections and not meaningful(sections[heading])]
    unresolved = find_unresolved_markers(text)

    approval = sections.get("Human Approval", "")
    approval_pending = not bool(re.search(r"Decision:\s*Approved\b", approval, re.I))
    completed = len(required) - len(set(missing + empty))
    coverage = round(100 * completed / len(required))

    structurally_complete = not missing and not empty and not unresolved
    result = {
        "type": work_type,
        "artifact_sha256": artifact_sha256,
        "structural_coverage": coverage,
        "structurally_complete": structurally_complete,
        "missing_sections": missing,
        "empty_sections": empty,
        "unresolved_markers": unresolved,
        "human_approval_pending": approval_pending,
        "ready_for_spec": False,
        "note": "Independent cold-context semantic evaluation (readiness-eval) and explicit human approval are still required.",
    }
    print(json.dumps(result, indent=2))
    return 0 if structurally_complete else 1


if __name__ == "__main__":
    sys.exit(main())
