"""Flagship acceptance scenarios against the commerce lab fixture."""

from __future__ import annotations

import json
import unittest

from tests.support import TempRepoCase, cli, cli_json, head, run_git

from butterfly import engine


def analyze(repo, base="HEAD~1", head_rev="HEAD"):
    return engine.analyze_repository(repo, mode="base-head", base=base, head=head_rev,
                                     use_cache=False)


def categories(document):
    return {change["category"] for change in document["change_set"]["changes"]}


def changed_qualnames(document, category=None):
    return {
        change["qualname"] for change in document["change_set"]["changes"]
        if category is None or change["category"] == category
    }


def affected(document):
    return {finding["affected"]["qualname"] for finding in document["impact"]["findings"]}


def findings_for(document, qualname):
    return [f for f in document["impact"]["findings"]
            if f["affected"]["qualname"] == qualname]


class ScenarioOneSignature(TempRepoCase):
    scenario = "signature-change"

    def test_signature_change_propagates_to_callers_tests_and_workflow(self):
        result = analyze(self.repo)
        document = result.document
        self.assertIn("app.services.payments.process_payment",
                      changed_qualnames(document, "signature_changed"))
        affected_names = affected(document)
        self.assertIn("app.services.orders.create_order", affected_names)
        self.assertIn("app.api.checkout", affected_names)
        self.assertIn("checkout", document["impact"]["summary"]["affected_workflows"])
        selected = {test["test"] for test in document["tests"]["selected"]}
        self.assertTrue(any("test_process_payment" in name for name in selected))
        # Evidence must reconstruct from real edges and point at real locations.
        finding = findings_for(document, "app.services.orders.create_order")[0]
        path = finding["evidence"]["path"]
        self.assertTrue(path)
        for step in path:
            self.assertIn(step["edge"], {"calls", "references", "exposes_api", "tests",
                                         "depends_on", "reads", "writes"})
            self.assertIsNotNone(step["location"])
        self.assertEqual(finding["change"]["qualname"],
                         "app.services.payments.process_payment")

    def test_no_removal_or_contract_noise_is_invented(self):
        document = analyze(self.repo).document
        self.assertNotIn("entity_removed", categories(document))
        self.assertNotIn("contract_changed", categories(document))
        # The body genuinely changed too (it now hardcodes "USD"); the reported
        # primary rule must still be the signature rule.
        finding = findings_for(document, "app.services.orders.create_order")[0]
        self.assertEqual(finding["change"]["category"], "signature_changed")


class ScenarioTwoApiContract(TempRepoCase):
    scenario = "api-response-field-removed"

    def test_contract_break_is_detected_and_policy_fails(self):
        result = analyze(self.repo)
        document = result.document
        contract = [c for c in document["change_set"]["changes"]
                    if c["category"] == "contract_changed"]
        self.assertTrue(contract, "expected a contract change")
        self.assertTrue(any("response_field_removed" in c["detail"] for c in contract))
        self.assertIn("POST /checkout", {c["qualname"] for c in contract})
        self.assertEqual(document["policy"]["verdict"], "FAIL")
        self.assertIn("API-001", document["policy"]["triggered"])

    def test_known_consumer_is_linked_and_dynamic_consumer_is_unknown(self):
        document = analyze(self.repo).document
        names = affected(document)
        self.assertIn("app.clients.checkout_client.submit_checkout", names)
        self.assertNotIn("app.clients.checkout_client.submit_checkout_dynamic", names)
        unresolved = {record["category"] for record in document["unresolved"]}
        self.assertIn("dynamic_api_consumer", unresolved)
        consumer_finding = findings_for(document, "app.clients.checkout_client.submit_checkout")[0]
        self.assertEqual(consumer_finding["consequence"], "potential_consequence")
        self.assertIn("inferred", json.dumps(consumer_finding["evidence"]))

    def test_cli_exit_code_is_one(self):
        result = cli(self.repo, "check", "--base", "HEAD~1", "--head", "HEAD")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Policy verdict: FAIL", result.stdout)


class ScenarioThreeSchema(TempRepoCase):
    scenario = "database-column-removed"

    def test_column_removal_reaches_readers(self):
        document = analyze(self.repo).document
        removed = [c for c in document["change_set"]["changes"]
                   if c["category"] == "schema_object_removed"]
        self.assertIn("orders.currency", {c["qualname"] for c in removed})
        names = affected(document)
        self.assertIn("app.services.orders.fetch_order", names)
        self.assertIn("app.services.orders.create_order", names)
        # The payments table is untouched by this scenario; inventing an impact
        # there would be a false positive.
        self.assertNotIn("app.services.payments.process_payment", names)
        selected = {t["test"] for t in document["tests"]["selected"]}
        self.assertIn("tests.test_orders.test_fetch_order_reports_currency", selected)

    def test_declaration_removal_is_distinguished_from_reference(self):
        document = analyze(self.repo).document
        # The column node still exists because SQL still mentions it; the *declaration*
        # disappearing is what is reported.
        self.assertNotIn("entity_removed", categories(document))


class ScenarioFourConfig(TempRepoCase):
    scenario = "config-key-rename"

    def test_config_key_removal_reaches_stale_reader(self):
        document = analyze(self.repo).document
        removed = [c for c in document["change_set"]["changes"]
                   if c["category"] == "config_declaration_removed"]
        self.assertIn("CHECKOUT_CURRENCY", {c["qualname"] for c in removed})
        self.assertIn("app.services.orders.fetch_order", affected(document))
        finding = findings_for(document, "app.services.orders.fetch_order")[0]
        self.assertEqual(finding["change"]["qualname"], "CHECKOUT_CURRENCY")

    def test_renamed_key_is_also_reported_as_new(self):
        document = analyze(self.repo).document
        added = [c for c in document["change_set"]["changes"]
                 if c["category"] in ("config_declaration_added", "entity_added")]
        self.assertIn("CHECKOUT_CURRENCY_CODE", {c["qualname"] for c in added})


class ScenarioFiveDynamic(TempRepoCase):
    scenario = "dynamic-plugin"

    def test_uncertainty_is_explicit(self):
        document = analyze(self.repo).document
        self.assertEqual(document["status"], "PARTIAL")
        unresolved = {record["category"] for record in document["unresolved"]}
        self.assertIn("dynamic_import", unresolved)
        self.assertIn("dynamic_dispatch", unresolved)
        codes = {item["code"] for item in document["limitations"]["items"]}
        self.assertIn("DYNAMIC_CONSTRUCTS", codes)

    def test_strict_check_does_not_pass(self):
        strict = cli(self.repo, "check", "--base", "HEAD~1", "--head", "HEAD", "--strict")
        self.assertEqual(strict.returncode, 4, strict.stream if hasattr(strict, "stream")
                         else strict.stderr)
        self.assertNotIn("Policy verdict: PASS", strict.stdout)

    def test_inventory_dependency_is_not_fabricated(self):
        document = analyze(self.repo).document
        # app.api no longer imports inventory, so no static edge may claim it does.
        self.assertNotIn("app.services.inventory.reserve", affected(document))


class ScenarioSixFormatting(TempRepoCase):
    scenario = "formatting-only"

    def test_formatting_only_change_is_not_behavioural(self):
        document = analyze(self.repo).document
        self.assertEqual(document["change_set"]["changes"], [])
        self.assertEqual(document["impact"]["findings"], [])
        files = document["change_set"]["file_changes"]
        self.assertTrue(files)
        self.assertTrue(all(not entry["semantic"] for entry in files))
        notes = " ".join(document["change_set"]["notes"])
        self.assertIn("semantically neutral", notes)


class ScenarioSevenCycle(TempRepoCase):
    scenario = "dependency-cycle"

    def test_analysis_terminates_and_is_deterministic(self):
        first = analyze(self.repo)
        second = analyze(self.repo)
        self.assertTrue(first.document["graphs"]["new"]["has_cycle"])
        ids_first = [f["impact_id"] for f in first.document["impact"]["findings"]]
        ids_second = [f["impact_id"] for f in second.document["impact"]["findings"]]
        self.assertEqual(ids_first, ids_second)
        self.assertEqual([f["affected"]["qualname"] for f in first.document["impact"]["findings"]],
                         [f["affected"]["qualname"] for f in second.document["impact"]["findings"]])


class ScenarioNineIncremental(TempRepoCase):
    def test_incremental_matches_full_rebuild_after_symbol_removal(self):
        repo = self.repo
        # Populate the cache.
        warm = engine.index_repository(repo)
        payments = repo / "app" / "services" / "payments.py"
        text = payments.read_text(encoding="utf-8")
        payments.write_text(
            text.replace("PAYMENT_TIMEOUT_SECONDS = 30\n", ""),
            encoding="utf-8",
        )
        from tests.support import commit_all
        commit_all(repo, "remove constant")
        incremental = engine.index_repository(repo, use_cache=True)
        full = engine.index_repository(repo, use_cache=False)
        self.assertEqual(incremental.build.graph.digest(), full.build.graph.digest())
        self.assertNotIn("constant:app.services.payments.PAYMENT_TIMEOUT_SECONDS",
                         incremental.build.graph.nodes)
        self.assertFalse(
            any(edge.dst == "constant:app.services.payments.PAYMENT_TIMEOUT_SECONDS"
                for edge in incremental.build.graph.edges.values()),
            "stale dependency edge survived incremental indexing",
        )
        self.assertNotEqual(warm.build.graph.digest(), incremental.build.graph.digest())


class WorkflowDeclarationTests(TempRepoCase):
    def test_declared_workflow_members_resolve(self):
        result = analyze(self.repo, base="HEAD", head_rev="HEAD")
        workflows = {w["id"]: w for w in result.document["workflows"]}
        self.assertIn("checkout", workflows)
        self.assertEqual(workflows["checkout"]["criticality"], "critical")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
