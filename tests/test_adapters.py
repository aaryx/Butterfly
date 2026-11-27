"""Tests for the language-independent IR and adapter contract."""

from __future__ import annotations

import json
import unittest

from butterfly.adapters import (
    DEFAULT_ADAPTER_REGISTRY,
    IR_SCHEMA_VERSION,
    AdapterAvailability,
    AdapterCapability,
    AdapterRegistry,
    IRModule,
    PythonAdapter,
    ir_from_python_facts,
    ir_to_file_facts,
)
from butterfly.pyextract import extract_python
from butterfly.store import facts_from_dict


class AdapterContractTests(unittest.TestCase):
    def test_capability_contract_validation(self):
        cap = AdapterCapability(
            language="python",
            adapter_name="test.py",
            adapter_version="0.4.0",
            supported_versions=("3.11",),
            extensions=(".py",),
            parser="python.ast",
            semantic_backend="builtin",
            supported_relations=("calls", "imports"),
            limitations=("static only",),
        )
        cap.validate()
        self.assertEqual(cap.to_dict()["language"], "python")

        with self.assertRaises(ValueError):
            AdapterCapability(
                language="Python",  # must be lowercase
                adapter_name="bad",
                adapter_version="1",
                supported_versions=("3.11",),
                extensions=(".py",),
                parser="ast",
                semantic_backend="builtin",
                supported_relations=("calls",),
                limitations=(),
            ).validate()

        with self.assertRaises(ValueError):
            AdapterCapability(
                language="custom",
                adapter_name="bad-rel",
                adapter_version="1",
                supported_versions=("1",),
                extensions=(".x",),
                parser="ast",
                semantic_backend="builtin",
                supported_relations=("invented_edge",),
                limitations=(),
            ).validate()

        with self.assertRaises(ValueError):
            AdapterCapability(
                language="custom",
                adapter_name="bad-budget",
                adapter_version="1",
                supported_versions=("1",),
                extensions=(".x",),
                parser="ast",
                semantic_backend="builtin",
                supported_relations=("calls",),
                limitations=(),
                resource_budgets={"max_file_bytes": 0, "timeout_ms": 100, "max_output_bytes": 100},
            ).validate()

    def test_python_adapter_probe_and_ir_roundtrip(self):
        adapter = PythonAdapter()
        avail = adapter.probe()
        self.assertTrue(avail.available)
        self.assertEqual(avail.status, "ready")

        src = (
            "from .util import helper\n"
            "__all__ = ['run']\n"
            "def run(flag):\n"
            "    bus.publish('orders.created', env='prod')\n"
            "    return helper()\n"
        )
        facts = extract_python("app/main.py", "app.main", src, "hash123")
        ir = ir_from_python_facts(facts)
        self.assertEqual(ir.schema_version, IR_SCHEMA_VERSION)
        self.assertEqual(ir.language, "python")
        self.assertEqual([e.name for e in ir.exports], ["run"])

        restored = ir_to_file_facts(ir)
        self.assertEqual(restored.language, "python")
        self.assertEqual(restored.all_exports, ["run"])
        self.assertEqual(len(restored.calls), len(facts.calls))
        self.assertEqual(restored.calls[0].kw_strings, facts.calls[0].kw_strings)

        # Store deserialization compatibility
        from dataclasses import asdict

        dict_round = facts_from_dict(asdict(restored))
        self.assertEqual(dict_round.language, "python")

    def test_registry_handles_missing_optional_backend_honestly(self):
        class StubUnavailableAdapter:
            capability = AdapterCapability(
                language="toy",
                adapter_name="butterfly.toy",
                adapter_version="0.1.0",
                supported_versions=("1.0",),
                extensions=(".toy",),
                parser="toy.parser",
                semantic_backend="toy-external",
                supported_relations=("calls",),
                limitations=("requires external toy binary",),
                required_dependencies=("nonexistent-toy-bin",),
                optional_backend=True,
            )

            def probe(self) -> AdapterAvailability:
                return AdapterAvailability(
                    language="toy",
                    available=False,
                    status="unavailable",
                    reason="binary missing",
                    missing_dependencies=("nonexistent-toy-bin",),
                )

            def extract_file(self, rel_path: str, module: str, text: str, content_hash: str, *, is_package: bool = False) -> IRModule:
                return IRModule(
                    path=rel_path,
                    module=module,
                    language="toy",
                    status="unsupported_backend",
                    content_hash=content_hash,
                    diagnostics=["missing dependency: nonexistent-toy-bin"],
                )

        reg = AdapterRegistry()
        reg.register(PythonAdapter())
        reg.register(StubUnavailableAdapter())
        probes = reg.probe_all()
        self.assertEqual(probes["python"]["availability"]["status"], "ready")
        self.assertEqual(probes["toy"]["availability"]["status"], "unavailable")
        self.assertEqual(probes["toy"]["availability"]["missing_dependencies"], ["nonexistent-toy-bin"])
        self.assertIsNotNone(reg.for_extension(".TOY"))

    def test_doctor_reports_default_adapter_capabilities(self):
        import tempfile
        from contextlib import redirect_stdout
        from io import StringIO
        from pathlib import Path
        from butterfly.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "app"
            repo.mkdir()
            (repo / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
            buf = StringIO()
            with redirect_stdout(buf):
                code = main(["--path", str(repo), "doctor", "--format", "json"])
            self.assertEqual(code, 0)
            doc = json.loads(buf.getvalue())
            self.assertIn("adapters", doc)
            self.assertIn("python", doc["adapters"]["adapters"])
            self.assertEqual(
                DEFAULT_ADAPTER_REGISTRY.get("python").capability.adapter_name,
                doc["adapters"]["adapters"]["python"]["capability"]["adapter_name"],
            )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
