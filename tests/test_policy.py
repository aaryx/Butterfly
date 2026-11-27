"""Policy validation, verdicts and determinism."""

from __future__ import annotations

import json
import unittest

from tests.support import ROOT  # noqa: F401

from butterfly.errors import ConfigError
from butterfly.policy import DEFAULT_POLICY, evaluate, validate_policy


def document(**overrides):
    base = {
        "status": "COMPLETE",
        "change_set": {"changes": []},
        "impact": {"findings": [], "summary": {"affected_entities": 0,
                                               "affected_workflows": []}},
        "tests": {"selected": []},
        "limitations": {"blocking_count": 0, "coverage": {"unresolved": {"blocking": 0}}},
        "workflows": [],
    }
    base.update(overrides)
    return base


class ValidationTests(unittest.TestCase):
    def test_default_policy_is_valid(self):
        validate_policy(DEFAULT_POLICY)

    def test_unknown_key_is_rejected(self):
        with self.assertRaises(ConfigError):
            validate_policy({"rules": [], "surprise": True})

    def test_unknown_rule_type_is_rejected(self):
        with self.assertRaises(ConfigError):
            validate_policy({"rules": [{"id": "X", "type": "not_a_rule"}]})

    def test_duplicate_ids_are_rejected(self):
        with self.assertRaises(ConfigError):
            validate_policy({"rules": [
                {"id": "X", "type": "incomplete_analysis"},
                {"id": "X", "type": "incomplete_analysis"},
            ]})

    def test_invalid_verdict_is_rejected(self):
        with self.assertRaises(ConfigError):
            validate_policy({"rules": [{"id": "X", "type": "incomplete_analysis",
                                        "verdict": "maybe"}]})


class VerdictTests(unittest.TestCase):
    def test_clean_analysis_passes(self):
        verdict = evaluate(validate_policy(DEFAULT_POLICY), document())
        self.assertEqual(verdict["verdict"], "PASS")

    def test_incomplete_analysis_yields_warn_by_default(self):
        verdict = evaluate(validate_policy(DEFAULT_POLICY), document(status="PARTIAL"))
        self.assertEqual(verdict["verdict"], "WARN")
        self.assertIn("UNC-001", verdict["triggered"])

    def test_unknown_handling_can_be_strict(self):
        policy = validate_policy({
            "unknown_handling": "unknown",
            "rules": [{"id": "UNC-001", "type": "incomplete_analysis", "verdict": "unknown"}],
        })
        self.assertEqual(evaluate(policy, document(status="PARTIAL"))["verdict"], "UNKNOWN")

    def test_breaking_contract_fails(self):
        doc = document(change_set={"changes": [{
            "category": "contract_changed",
            "potentially_breaking": True,
            "qualname": "POST /checkout",
            "detail": "response_field_removed",
        }]})
        verdict = evaluate(validate_policy(DEFAULT_POLICY), doc)
        self.assertEqual(verdict["verdict"], "FAIL")
        self.assertIn("API-001", verdict["triggered"])

    def test_critical_workflow_warns(self):
        doc = document(
            impact={"findings": [], "summary": {"affected_entities": 1,
                                                "affected_workflows": ["checkout"]}},
            workflows=[{"id": "checkout", "criticality": "critical"}],
        )
        verdict = evaluate(validate_policy(DEFAULT_POLICY), doc)
        self.assertEqual(verdict["verdict"], "WARN")
        self.assertIn("WF-001", verdict["triggered"])

    def test_scale_rule(self):
        doc = document(impact={"findings": [], "summary": {"affected_entities": 10_000,
                                                            "affected_workflows": []}})
        verdict = evaluate(validate_policy(DEFAULT_POLICY), doc)
        self.assertIn("SCALE-001", verdict["triggered"])

    def test_evaluation_is_deterministic(self):
        doc = document(status="PARTIAL")
        policy = validate_policy(DEFAULT_POLICY)
        first = evaluate(policy, doc)
        second = evaluate(policy, doc)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_pass_is_not_a_safety_claim(self):
        verdict = evaluate(validate_policy(DEFAULT_POLICY), document())
        self.assertIn("not a guarantee", verdict["note"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
