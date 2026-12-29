#!/usr/bin/env python3
"""Run deterministic structural checks on a spec.md.

This cannot verify truth, feasibility, semantic quality, or human approval.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path


REQUIRED_HEADINGS = {
    "project": [
        "Intent Traceability",
        "System Context",
        "Actors, Roles, and Permissions",
        "Capabilities and Workflows",
        "Functional and Business Requirements",
        "Architecture Overview",
        "Tenancy and Isolation Model",
        "Technology Stack",
        "Application and Service Architecture",
        "Data and Storage Architecture",
        "Identity, Access, and Authorization",
        "Integrations and Tools",
        "Agent Architecture",
        "Agent Harness and Orchestration",
        "LLM and Model Strategy",
        "LLM Router",
        "Knowledge, Context, Memory, and Files",
        "Human-in-the-Loop Controls",
        "Security, Privacy, and Compliance",
        "Infrastructure and Deployment",
        "Scalability, Reliability, Performance, and Cost",
        "Observability and Operations",
        "AI Evals and Quality Assurance",
        "Compatibility, Migration, Rollout, and Rollback",
        "Acceptance Scenarios",
        "Decision Register",
        "Constraints, Dependencies, Assumptions, and Risks",
        "Requirement Traceability",
        "Open Decisions",
        "Human Approval",
    ],
    "feature": [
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
    ],
    "improvement": [
        "Intent Traceability",
        "Parent Architecture and Inherited Decisions",
        "Verified Current Behavior and Baseline",
        "Desired Delta and Invariants",
        "Architecture and Technology Impact",
        "Data, Integration, Security, and AI Impact",
        "Performance, Reliability, Scale, and Cost",
        "Regression Boundary",
        "Measurement, Observability, and Comparison",
        "Rollout and Rollback",
        "Acceptance Scenarios and Evals",
        "Decision Register",
        "Constraints, Dependencies, Assumptions, and Risks",
        "Requirement Traceability",
        "Open Decisions",
        "Human Approval",
    ],
    "bug": [
        "Intent Traceability",
        "Parent Architecture and Inherited Decisions",
        "Verified Evidence and Affected Conditions",
        "Expected and Restored Behavior",
        "Cause Status and Investigation Boundary",
        "Containment, Data Repair, and Customer Safety",
        "Architecture and Technology Impact",
        "Data, Integration, Security, and AI Impact",
        "Failure, Recovery, and Compatibility",
        "Observability and Detection",
        "Rollout, Remediation, and Rollback",
        "Acceptance and Regression Scenarios",
        "Decision Register",
        "Constraints, Dependencies, Assumptions, and Risks",
        "Requirement Traceability",
        "Open Decisions",
        "Human Approval",
    ],
}

REQUIRED_FAMILIES = {
    "project": {"FR", "AC", "DEC"},
    "feature": {"FR", "AC"},
    "improvement": {"FR", "NFR", "AC"},
    "bug": {"FR", "AC"},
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
ID_PATTERN = re.compile(r"\b(FR|BR|DR|IR|SEC|NFR|AI|OBS|AC|DEC)-(\d{3})\b")
DEFINITION_PATTERN = re.compile(r"^\s*-\s*`?((?:FR|BR|DR|IR|SEC|NFR|AI|OBS|AC)-\d{3})`?\s*(?::|verifies\b)", re.M)
DECISION_ROW_PATTERN = re.compile(r"^\|\s*`?(DEC-\d{3})`?\s*\|", re.M)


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
    for number, line in enumerate(text.splitlines(), start=1):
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
            unresolved.append({"line": number, "text": line.strip()[:160]})
    return unresolved


def sections(text: str) -> dict[str, str]:
    matches = list(re.finditer(r"^##\s+(.+?)\s*$", text, re.M))
    result: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        result[match.group(1).strip()] = text[match.end():end].strip()
    return result


def detect_type(text: str) -> str | None:
    match = re.search(r"^Type:\s*(Project|Product|Feature|Improvement|Bug)\s*$", text, re.I | re.M)
    if not match:
        return None
    value = match.group(1).lower()
    return "project" if value == "product" else value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--type", choices=sorted(REQUIRED_HEADINGS))
    args = parser.parse_args()

    raw_bytes = args.path.read_bytes()
    text = raw_bytes.decode("utf-8")
    artifact_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    work_type = args.type or detect_type(text)
    if not work_type:
        print(json.dumps({"error": "Could not detect specification type; pass --type."}, indent=2))
        return 2

    parsed = sections(text)
    required = REQUIRED_HEADINGS[work_type]
    missing_headings = [heading for heading in required if heading not in parsed]
    empty_headings = [heading for heading in required if heading in parsed and not parsed[heading].strip()]
    unresolved = find_unresolved_markers(text)

    definitions = DEFINITION_PATTERN.findall(text) + DECISION_ROW_PATTERN.findall(text)
    counts = collections.Counter(definitions)
    duplicate_definitions = sorted(identifier for identifier, count in counts.items() if count > 1)
    present_families = {match.group(1) for match in ID_PATTERN.finditer(text)}
    missing_families = sorted(REQUIRED_FAMILIES[work_type] - present_families)

    intent_match = re.search(r"^Intent:\s*(.+?)\s*$", text, re.I | re.M)
    intent_reference_present = bool(intent_match and not line_has_unresolved_marker(intent_match.group(1)))
    approval = parsed.get("Human Approval", "")
    decision_approved = bool(re.search(r"Decision:\s*Approved\b", approval, re.I))
    evidence_match = re.search(r"^\s*-?\s*Approval evidence:\s*(.*?)\s*$", approval, re.I | re.M)
    evidence_value = evidence_match.group(1).strip() if evidence_match else ""
    approval_evidence_pending = not evidence_value or evidence_value.lower() == "pending"
    approval_recorded = decision_approved and not approval_evidence_pending

    complete_headings = len(required) - len(set(missing_headings + empty_headings))
    coverage = round(100 * complete_headings / len(required))
    structurally_complete = not any(
        [missing_headings, empty_headings, unresolved, duplicate_definitions, missing_families]
    ) and intent_reference_present

    result = {
        "type": work_type,
        "artifact_sha256": artifact_sha256,
        "heading_coverage": coverage,
        "structurally_complete": structurally_complete,
        "missing_headings": missing_headings,
        "empty_headings": empty_headings,
        "unresolved_markers": unresolved,
        "duplicate_definitions": duplicate_definitions,
        "missing_required_identifier_families": missing_families,
        "intent_reference_present": intent_reference_present,
        "human_approval_recorded": approval_recorded,
        "approval_evidence_pending": approval_evidence_pending,
        "ready_for_plan": False,
        "note": "Independent cold-context semantic evaluation (readiness-eval), source verification, feasibility, and explicit human approval of the exact version remain required.",
    }
    print(json.dumps(result, indent=2))
    return 0 if structurally_complete else 1


if __name__ == "__main__":
    sys.exit(main())
