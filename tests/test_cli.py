"""CLI contract: exit codes, formats, machine-readable output, restart behaviour."""

from __future__ import annotations

import json
import re
import unittest

from tests.support import TempRepoCase, cli, cli_json

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class BasicCommands(TempRepoCase):
    def test_version(self):
        result = cli(self.repo, "version")
        self.assertEqual(result.returncode, 0)
        self.assertRegex(result.stdout.strip(), r"^butterfly \d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?$")

    def test_doctor(self):
        result = cli(self.repo, "doctor")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[  ok]", result.stdout)
        payload = json.loads(cli(self.repo, "doctor", "--format", "json").stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(any(check["check"] == "git" for check in payload["checks"]))

    def test_init_creates_configuration(self):
        result = cli(self.repo, "init")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.repo / ".butterfly" / "config.json").exists())
        self.assertTrue((self.repo / ".butterfly" / "policy.json").exists())
        # Running again must not destroy anything.
        again = cli(self.repo, "init")
        self.assertEqual(again.returncode, 0)

    def test_status(self):
        result = cli(self.repo, "status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("BUTTERFLY status", result.stdout)


class AnalyzeContract(TempRepoCase):
    scenario = "signature-change"

    def test_json_document_shape(self):
        code, document, stderr = cli_json(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD")
        self.assertEqual(code, 0, stderr)
        for key in ("tool", "comparison", "status", "change_set", "impact", "tests",
                    "coverage", "limitations", "policy", "files", "graphs"):
            self.assertIn(key, document)
        self.assertEqual(document["tool"]["schema_version"], 1)
        self.assertIn(document["status"], {"COMPLETE", "PARTIAL"})
        self.assertTrue(document["impact"]["findings"])

    def test_machine_output_has_no_ansi(self):
        for fmt in ("json", "human", "markdown", "sarif"):
            result = cli(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD",
                         "--format", fmt)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIsNone(ANSI.search(result.stdout), f"ANSI escapes in {fmt} output")

    def test_sarif_is_valid_and_located(self):
        result = cli(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD",
                     "--format", "sarif")
        document = json.loads(result.stdout)
        self.assertEqual(document["version"], "2.1.0")
        run = document["runs"][0]
        self.assertEqual(run["tool"]["driver"]["name"], "butterfly")
        self.assertTrue(run["results"])
        first = run["results"][0]
        self.assertIn("ruleId", first)
        self.assertIn(first["level"], {"error", "warning", "note"})
        region = first["locations"][0]["physicalLocation"]["region"]
        self.assertIsInstance(region["startLine"], int)
        self.assertGreaterEqual(region["startLine"], 1)

    def test_report_survives_process_restart(self):
        analyzed = cli(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD",
                       "--format", "json")
        ids_before = [f["impact_id"] for f in json.loads(analyzed.stdout)["impact"]["findings"]]
        reported = cli(self.repo, "report", "--format", "json")
        self.assertEqual(reported.returncode, 0, reported.stderr)
        ids_after = [f["impact_id"] for f in json.loads(reported.stdout)["impact"]["findings"]]
        self.assertEqual(ids_before, ids_after)

    def test_explain_finding(self):
        analyzed = cli(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD")
        self.assertEqual(analyzed.returncode, 0)
        explained = cli(self.repo, "explain", "IMPACT-0001")
        self.assertEqual(explained.returncode, 0, explained.stderr)
        self.assertIn("evidence path", explained.stdout)
        self.assertIn("IMPACT-0001", explained.stdout)

    def test_explain_unknown_id_is_usage_error(self):
        cli(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD")
        result = cli(self.repo, "explain", "IMPACT-9999")
        self.assertEqual(result.returncode, 2)
        self.assertIn("E_USAGE", result.stderr)

    def test_explain_without_analysis_is_usage_error(self):
        result = cli(self.repo, "explain", "IMPACT-0001")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no stored analysis", result.stderr)

    def test_require_complete_on_partial_analysis(self):
        result = cli(self.repo, "analyze", "--base", "HEAD~1", "--head", "HEAD",
                     "--require-complete")
        self.assertEqual(result.returncode, 4)

    def test_missing_base_is_usage_error(self):
        result = cli(self.repo, "analyze", "--base", "HEAD")
        self.assertEqual(result.returncode, 2)

    def test_invalid_ref_fails_cleanly(self):
        result = cli(self.repo, "analyze", "--base", "--upload-pack=evil", "--head", "HEAD")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)


class PolicyExitCodes(TempRepoCase):
    scenario = "api-response-field-removed"

    def test_breaking_contract_fails(self):
        result = cli(self.repo, "check", "--base", "HEAD~1", "--head", "HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Policy verdict: FAIL", result.stdout)

    def test_policy_command(self):
        result = cli(self.repo, "policy", "check", "--base", "HEAD~1", "--head", "HEAD",
                     "--format", "json")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["verdict"], "FAIL")
        self.assertIn("API-001", payload["triggered"])


class DynamicScenarioExitCodes(TempRepoCase):
    scenario = "dynamic-plugin"

    def test_strict_check_returns_four(self):
        result = cli(self.repo, "check", "--base", "HEAD~1", "--head", "HEAD", "--strict")
        self.assertEqual(result.returncode, 4)

    def test_non_strict_check_does_not_fail(self):
        result = cli(self.repo, "check", "--base", "HEAD~1", "--head", "HEAD")
        self.assertEqual(result.returncode, 0)


class GraphAndCoverage(TempRepoCase):
    def test_graph_dot(self):
        result = cli(self.repo, "graph")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("digraph"))
        self.assertIn("->", result.stdout)

    def test_graph_json(self):
        result = cli(self.repo, "graph", "--format", "json")
        payload = json.loads(result.stdout)
        self.assertIn("nodes", payload)
        self.assertIn("edges", payload)

    def test_index_then_impact_symbol(self):
        indexed = cli(self.repo, "index", "--format", "json")
        self.assertEqual(indexed.returncode, 0, indexed.stderr)
        payload = json.loads(indexed.stdout)
        self.assertGreater(payload["stats"]["nodes"], 10)
        impact = cli(self.repo, "impact", "--symbol", "app.services.payments.process_payment",
                     "--format", "json")
        self.assertEqual(impact.returncode, 0, impact.stderr)
        document = json.loads(impact.stdout)
        dependents = {item["node"] for item in document["dependents"]}
        self.assertIn("app.services.orders.create_order", dependents)

    def test_impact_by_file(self):
        cli(self.repo, "index")
        result = cli(self.repo, "impact", "--file", "app/services/payments.py",
                     "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertTrue(document["entities"])
        self.assertTrue(document["dependents"])

    def test_coverage(self):
        result = cli(self.repo, "coverage", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["analysis_status"], "PARTIAL")
        self.assertIn("call_resolution", document)
        self.assertIsNotNone(document["call_resolution"]["rate"])

    def test_tests_command(self):
        result = cli(self.repo, "tests", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertIn("selected", document)
        self.assertIn("guarantee", document)

    def test_diff_command(self):
        result = cli(self.repo, "diff", "--base", "HEAD", "--head", "HEAD", "--format", "json")
        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["changes"], [])


class CacheCommands(TempRepoCase):
    def test_cache_lifecycle(self):
        cli(self.repo, "index")
        status = cli(self.repo, "cache", "status", "--format", "json")
        payload = json.loads(status.stdout)
        self.assertTrue(payload["exists"])
        cleared = cli(self.repo, "cache", "clear")
        self.assertEqual(cleared.returncode, 0)
        after = json.loads(cli(self.repo, "cache", "status", "--format", "json").stdout)
        self.assertFalse(after["exists"])

    def test_unknown_command_exits_two(self):
        result = cli(self.repo, "definitely-not-a-command")
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
