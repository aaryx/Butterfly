"""Policy evaluation: separate from analysis findings.

A PASS means the configured policy requirements were satisfied. It never means
the change is safe. Verdicts are deterministic and every verdict names the rules
that produced it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from .config import POLICY_FILE, CONFIG_DIR
from .errors import ConfigError
from .util import stable_digest

ALLOWED_VERDICTS = {"fail", "warn", "unknown", "ignore"}
ALLOWED_RULE_TYPES = {
    "breaking_contract_change",
    "critical_workflow_affected",
    "incomplete_analysis",
    "unresolved_blocking_references",
    "max_affected_entities",
    "missing_test_evidence",
}
ALLOWED_TOP_KEYS = {"schema_version", "unknown_handling", "rules"}
ALLOWED_RULE_KEYS = {"id", "description", "type", "verdict", "params"}

DEFAULT_POLICY: dict[str, Any] = {
    "schema_version": 1,
    "unknown_handling": "warn",
    "rules": [
        {
            "id": "API-001",
            "description": "Fail on a detected breaking API contract change.",
            "type": "breaking_contract_change",
            "verdict": "fail",
        },
        {
            "id": "WF-001",
            "description": "Require review when a critical or high workflow is affected.",
            "type": "critical_workflow_affected",
            "verdict": "warn",
            "params": {"minimum_criticality": "high"},
        },
        {
            "id": "UNC-001",
            "description": "Report incomplete analysis instead of passing silently.",
            "type": "incomplete_analysis",
            "verdict": "unknown",
        },
        {
            "id": "UNC-002",
            "description": "Warn when blocking unresolved references remain.",
            "type": "unresolved_blocking_references",
            "verdict": "warn",
        },
        {
            "id": "TEST-001",
            "description": "Require full regression testing when a high-severity change has no "
                           "selected test.",
            "type": "missing_test_evidence",
            "verdict": "warn",
        },
        {
            "id": "SCALE-001",
            "description": "Warn when more than 200 entities are affected.",
            "type": "max_affected_entities",
            "verdict": "warn",
            "params": {"max_entities": 200},
        },
    ],
}


def default_policy_path(root: str) -> str:
    return os.path.join(root, CONFIG_DIR, POLICY_FILE)


def load_policy(root: str) -> dict[str, Any]:
    path = default_policy_path(root)
    if not os.path.exists(path):
        return json.loads(json.dumps(DEFAULT_POLICY))
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"policy is not valid JSON ({os.path.basename(path)} line {exc.lineno})") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read policy: {exc.strerror}") from exc
    return validate_policy(data)


def validate_policy(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ConfigError("policy root must be a JSON object")
    unknown = set(data) - ALLOWED_TOP_KEYS
    if unknown:
        raise ConfigError(f"unknown policy key(s): {', '.join(sorted(unknown))}")
    unknown_handling = data.get("unknown_handling", "warn")
    if unknown_handling not in {"pass", "warn", "unknown", "fail"}:
        raise ConfigError("unknown_handling must be pass|warn|unknown|fail")
    rules = data.get("rules", [])
    if not isinstance(rules, list):
        raise ConfigError("rules must be a list")
    seen: set[str] = set()
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ConfigError(f"rule #{index} must be an object")
        extra = set(rule) - ALLOWED_RULE_KEYS
        if extra:
            raise ConfigError(f"rule #{index} has unknown key(s): {', '.join(sorted(extra))}")
        identifier = rule.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ConfigError(f"rule #{index} needs a non-empty id")
        if identifier in seen:
            raise ConfigError(f"duplicate rule id: {identifier}")
        seen.add(identifier)
        if rule.get("type") not in ALLOWED_RULE_TYPES:
            raise ConfigError(
                f"rule {identifier} has unsupported type {rule.get('type')!r}",
                hint="supported: " + ", ".join(sorted(ALLOWED_RULE_TYPES)),
            )
        if rule.get("verdict", "warn") not in ALLOWED_VERDICTS:
            raise ConfigError(
                f"rule {identifier} verdict must be one of {', '.join(sorted(ALLOWED_VERDICTS))}")
        params = rule.get("params", {})
        if not isinstance(params, dict):
            raise ConfigError(f"rule {identifier} params must be an object")
    return {
        "schema_version": int(data.get("schema_version", 1)),
        "unknown_handling": unknown_handling,
        "rules": rules,
    }


@dataclass
class RuleResult:
    rule_id: str
    description: str
    rule_type: str
    configured_verdict: str
    triggered: bool
    details: list[str] = field(default_factory=list)
    verdict: str = "pass"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "description": self.description,
            "type": self.rule_type,
            "configured_verdict": self.configured_verdict,
            "triggered": self.triggered,
            "verdict": self.verdict,
            "details": list(self.details),
        }


def evaluate(policy: dict[str, Any], analysis: dict[str, Any], *,
             scope: str = "repository") -> dict[str, Any]:
    """Evaluate policy against a completed analysis document."""
    if scope not in {"repository", "change"}:
        raise ConfigError(f"unsupported policy evaluation scope: {scope!r}")
    results: list[RuleResult] = []
    findings = analysis.get("impact", {}).get("findings", [])
    change_set = analysis.get("change_set", {})
    summary = analysis.get("impact", {}).get("summary", {})
    global_status = analysis.get("status", "COMPLETE")
    tests = analysis.get("tests", {})
    limitations = analysis.get("limitations", {})
    scope_info = limitations.get("scope") if isinstance(limitations.get("scope"), dict) else None
    if scope == "change" and scope_info is not None:
        status = scope_info.get("change_status", global_status)
        effective_blocking_refs = int(scope_info.get("relevant_unresolved_references", 0))
        effective_blocking_count = int(scope_info.get("relevant_count", 0)) + int(
            scope_info.get("potentially_relevant_count", 0)
        )
    else:
        status = global_status
        effective_blocking_refs = (
            limitations.get("coverage", {}).get("unresolved", {}).get("blocking", 0)
            if isinstance(limitations.get("coverage"), dict)
            else limitations.get("blocking_count", 0)
        )
        effective_blocking_count = int(limitations.get("blocking_count", 0))

    breaking_contracts = [
        change for change in change_set.get("changes", [])
        if change.get("category") == "contract_changed" and change.get("potentially_breaking")
    ]
    affected_workflows = summary.get("affected_workflows", [])
    high_without_test = [
        finding for finding in findings
        if finding.get("severity") == "high"
        and finding.get("affected", {}).get("kind") != "test"
    ]

    for rule in policy["rules"]:
        rule_type = rule["type"]
        params = rule.get("params") or {}
        result = RuleResult(
            rule_id=rule["id"],
            description=rule.get("description", rule_type),
            rule_type=rule_type,
            configured_verdict=rule.get("verdict", "warn"),
            triggered=False,
        )
        if rule_type == "breaking_contract_change":
            if breaking_contracts:
                result.triggered = True
                result.details = [
                    f"{c.get('qualname')}: {c.get('detail')}" for c in breaking_contracts[:5]
                ]
        elif rule_type == "critical_workflow_affected":
            minimum = params.get("minimum_criticality", "high")
            order = {"low": 0, "normal": 1, "high": 2, "critical": 3}
            critical_workflows = [
                wf for wf in analysis.get("workflows", [])
                if wf.get("id") in affected_workflows
                and order.get(wf.get("criticality", "normal"), 0) >= order.get(minimum, 2)
            ]
            if critical_workflows:
                result.triggered = True
                result.details = [
                    f"{wf['id']} ({wf.get('criticality')}) is potentially affected"
                    for wf in critical_workflows
                ]
        elif rule_type == "incomplete_analysis":
            if status != "COMPLETE":
                result.triggered = True
                result.details = [
                    f"analysis status ({scope} scope) is {status}",
                    f"{effective_blocking_count} blocking limitation(s)",
                ]
        elif rule_type == "unresolved_blocking_references":
            if effective_blocking_refs:
                result.triggered = True
                result.details = [f"{effective_blocking_refs} unresolved reference(s) may hide consumers"]
        elif rule_type == "max_affected_entities":
            limit = int(params.get("max_entities", 200))
            affected = int(summary.get("affected_entities", 0))
            if affected > limit:
                result.triggered = True
                result.details = [f"{affected} affected entities exceed limit {limit}"]
        elif rule_type == "missing_test_evidence":
            if high_without_test and not tests.get("selected"):
                result.triggered = True
                result.details = [
                    f"{len(high_without_test)} high-severity consequence(s) with no selected test"
                ]
        result.verdict = rule.get("verdict", "warn") if result.triggered else "pass"
        results.append(result)

    triggered = [r for r in results if r.triggered]
    verdict = "PASS"
    if any(r.verdict == "fail" for r in triggered):
        verdict = "FAIL"
    elif status != "COMPLETE":
        handling = policy.get("unknown_handling", "warn")
        verdict = {"pass": verdict, "warn": "WARN", "unknown": "UNKNOWN",
                   "fail": "FAIL"}[handling]
    elif any(r.verdict == "warn" for r in triggered):
        verdict = "WARN"

    if scope == "change" and verdict == "PASS" and global_status != "COMPLETE":
        note = (
            f"Change-scoped PASS: configured policy requirements were satisfied within the "
            f"declared change scope (global repository status: {global_status}). This is not "
            f"proof of repository-wide safety."
        )
    else:
        note = (
            "A PASS means the configured policy requirements were satisfied. It is not a "
            "guarantee that the change is production-safe."
        )

    return {
        "verdict": verdict,
        "scope": scope,
        "effective_status": status,
        "global_status": global_status,
        "policy_id": "policy-" + stable_digest(
            [json.dumps(policy, sort_keys=True)])[:10],
        "unknown_handling": policy.get("unknown_handling", "warn"),
        "rules": [r.to_dict() for r in results],
        "triggered": [r.rule_id for r in triggered],
        "note": note,
    }


def write_default_policy(root: str, *, overwrite: bool = False) -> str:
    directory = os.path.join(root, CONFIG_DIR)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, POLICY_FILE)
    if os.path.exists(path) and not overwrite:
        return path
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(DEFAULT_POLICY, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return path
