"""Tests for TypeScript and JavaScript static intelligence adapter (Phase 5)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from butterfly import engine
from butterfly.adapters import DEFAULT_ADAPTER_REGISTRY
from butterfly.config import Config
from butterfly.model import EdgeKind, NodeKind, Resolution
from butterfly.resolve import build_graph
from butterfly.source import fs_snapshot
from butterfly.tsadapter import extract_ts_js_batch, probe_ts_backend
from tests.support import commit_all, run_git


def _ts_repo(files: dict[str, str], tmp: Path) -> Path:
    repo = tmp / "tsapp"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    run_git(repo, "init", "-q")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "base")
    return repo


class TypeScriptBackendTests(unittest.TestCase):
    def test_probe_detects_isolated_compiler_api(self):
        avail = probe_ts_backend("typescript")
        self.assertTrue(avail.available, avail.reason)
        self.assertEqual(avail.status, "ready")
        self.assertIsNotNone(DEFAULT_ADAPTER_REGISTRY.get("typescript"))
        self.assertIsNotNone(DEFAULT_ADAPTER_REGISTRY.get("javascript"))

    def test_missing_backend_degrades_explicitly_to_partial_never_silent(self):
        with mock.patch("shutil.which", return_value=None):
            avail = probe_ts_backend("typescript")
            self.assertFalse(avail.available)
            self.assertEqual(avail.status, "unavailable")
            self.assertIn("node", avail.missing_dependencies)
            irs = extract_ts_js_batch(
                [("src/a.ts", "src.a", "typescript", "export function f() {}", "h1", False)]
            )
            self.assertEqual(irs[0].status, "unsupported_backend")
            self.assertEqual(irs[0].unresolved[0].category, "unsupported_backend")

    def test_non_executing_guarantee_and_ts_js_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            sentinel_file = Path(td) / "EXECUTED.txt"
            repo = _ts_repo(
                {
                    ".butterfly/config.json": json.dumps(
                        {"schema_version": 1, "languages": ["python", "typescript", "javascript"]}
                    ),
                    "tsconfig.json": (
                        '{\n  // tsconfig comment\n  "compilerOptions": { "baseUrl": ".", "paths": { "@/*": ["src/*"] } }\n}\n'
                    ),
                    "src/types.ts": (
                        "export interface OrderPayload { id: string; amount: number; }\n"
                        "export type CurrencyCode = 'USD' | 'EUR';\n"
                    ),
                    "src/internal/base.ts": (
                        "export class BaseService {\n"
                        "  validate(amount: number): boolean { return amount > 0; }\n"
                        "}\n"
                    ),
                    "src/internal/orders.ts": (
                        "import { OrderPayload } from '@/types';\n"
                        "import { BaseService } from './base';\n"
                        "export default class OrderService extends BaseService {\n"
                        "  submit(p: OrderPayload): boolean {\n"
                        "    return this.validate(p.amount);\n"
                        "  }\n"
                        "}\n"
                    ),
                    "src/index.ts": "export { default as OrderService } from './internal/orders';\n",
                    "src/legacy.js": (
                        "const path = require('path');\n"
                        "function formatOut(x) { return path.basename(x); }\n"
                        "module.exports = { formatOut };\n"
                    ),
                    "src/app.ts": (
                        "import * as ns from './internal/base';\n"
                        "import OrderService from './internal/orders';\n"
                        "import { OrderPayload } from '@/types';\n"
                        "export const handleCheckout = (svc: OrderService, payload: OrderPayload): boolean => {\n"
                        "  const key = process.env.STRIPE_SECRET;\n"
                        "  const b = new ns.BaseService();\n"
                        "  b.validate(1);\n"
                        "  return svc.submit(payload);\n"
                        "};\n"
                    ),
                    "src/unsafe.ts": (
                        f"const fs = require('fs');\n"
                        f"throw new Error('must never execute');\n"
                        "export function loadPlugin(name: string, obj: any, k: string) {\n"
                        "  eval('1+1');\n"
                        "  new Proxy({}, {});\n"
                        "  obj[k]();\n"
                        "  return import(name);\n"
                        "}\n"
                    ),
                    "tests/app.test.ts": (
                        "import { handleCheckout } from '../src/app';\n"
                        "test('checkout calls handleCheckout', () => {\n"
                        "  return handleCheckout(null as any, { id: '1', amount: 5 });\n"
                        "});\n"
                    ),
                },
                Path(td),
            )
            cfg = Config(languages=["python", "typescript", "javascript"])
            snap = fs_snapshot(str(repo), cfg)
            res = build_graph(snap)

            self.assertFalse(sentinel_file.exists())
            self.assertGreaterEqual(res.coverage["typescript_files"], 6)
            self.assertEqual(res.coverage["javascript_files"], 1)

            edges = {(e.src, e.kind, e.dst) for e in res.graph.edges.values()}
            # Method call via `this.validate(...)` and inheritance
            self.assertIn(
                ("method:src.internal.orders.OrderService.submit", EdgeKind.CALLS, "method:src.internal.base.BaseService.validate"),
                edges,
            )
            # Class inheritance BaseService <- OrderService
            self.assertIn(
                ("class:src.internal.orders.OrderService", EdgeKind.INHERITS, "class:src.internal.base.BaseService"),
                edges,
            )
            # Type reference to interface OrderPayload
            self.assertIn(
                ("function:src.app.handleCheckout", EdgeKind.REFERENCES, "class:src.types.OrderPayload"),
                edges,
            )
            # Parameter annotation inferred call svc.submit
            self.assertIn(
                ("function:src.app.handleCheckout", EdgeKind.CALLS, "method:src.internal.orders.OrderService.submit"),
                edges,
            )
            # Environment read captured without secret value
            self.assertIn("env_var:STRIPE_SECRET", res.graph.nodes)
            # Test dependency captured
            self.assertIn(
                ("test:tests.app.test.checkout_calls_handleCheckout", EdgeKind.TESTS, "function:src.app.handleCheckout"),
                edges,
            )

            # Dynamic TS/JS constructs stay explicit blocking unresolved
            cats = {u["category"] for u in res.unresolved}
            self.assertIn("dynamic_code", cats)
            self.assertIn("dynamic_dispatch", cats)
            self.assertIn("dynamic_import", cats)

    def test_ts_semantic_change_propagates_to_caller_and_test(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _ts_repo(
                {
                    ".butterfly/config.json": json.dumps(
                        {"schema_version": 1, "languages": ["python", "typescript", "javascript"]}
                    ),
                    "src/pricing.ts": (
                        "export function calcTax(total: number): number {\n"
                        "  return total * 0.1;\n"
                        "}\n"
                    ),
                    "src/checkout.ts": (
                        "import { calcTax } from './pricing';\n"
                        "export function totalPrice(x: number): number {\n"
                        "  return x + calcTax(x);\n"
                        "}\n"
                    ),
                    "tests/checkout.test.ts": (
                        "import { totalPrice } from '../src/checkout';\n"
                        "test('total price adds tax', () => {\n"
                        "  return totalPrice(100);\n"
                        "});\n"
                    ),
                },
                Path(td),
            )
            # Change pricing.ts signature & implementation
            (repo / "src" / "pricing.ts").write_text(
                "export function calcTax(total: number, rate: number = 0.2): number {\n"
                "  return total * rate;\n"
                "}\n",
                encoding="utf-8",
            )
            commit_all(repo, "Add configurable rate to calcTax")

            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            changed = {c.qualname for c in analysis.change_set.changes}
            affected = {f.affected.qualname for f in analysis.findings()}
            self.assertIn("src.pricing.calcTax", changed)
            self.assertIn("src.checkout.totalPrice", affected)
            self.assertIn("tests.checkout.test.total_price_adds_tax", affected)
            self.assertTrue(
                any("checkout.test.ts" in t["path"] for t in analysis.selection.selected)
            )
            # Incremental cached analysis equals full uncached rebuild
            cached = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=True
            )
            self.assertEqual(
                cached.document["impact"]["findings"],
                analysis.document["impact"]["findings"],
            )
            # Second cached run must actually hit TS FactCache entries and stay identical
            from butterfly.store import cache_status
            from butterfly.config import load_config

            cfg = load_config(str(repo))
            status_before = cache_status(str(repo), config_fingerprint=cfg.fingerprint())
            self.assertGreater(status_before["entries"], 0)
            cached2 = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=True
            )
            self.assertEqual(
                cached2.document["impact"]["findings"],
                analysis.document["impact"]["findings"],
            )
            # Adding a new sibling TS file invalidates ts_env_digest so imports re-resolve
            (repo / "src" / "extra.ts").write_text("export function extra(): number { return 1; }\n", encoding="utf-8")
            (repo / "src" / "checkout.ts").write_text(
                (repo / "src" / "checkout.ts").read_text(encoding="utf-8")
                + "\nimport { extra } from './extra';\nexport function withExtra(): number { return extra(); }\n",
                encoding="utf-8",
            )
            wt = engine.analyze_repository(str(repo), mode="working-tree", use_cache=True)
            self.assertEqual(wt.build_new.parse_errors, [])
            edge_targets = {wt.build_new.graph.nodes[e.dst].qualname for e in wt.build_new.graph.edges.values()}
            self.assertIn("src.extra.extra", edge_targets)

    def test_prototype_key_identifiers_do_not_crash_ts_extractor(self):
        irs = extract_ts_js_batch(
            [
                (
                    "src/proto.ts",
                    "src.proto",
                    "typescript",
                    (
                        "export function example(x: any) {\n"
                        "  const constructor = x.constructor;\n"
                        "  const toString = () => 'ok';\n"
                        "  return toString();\n"
                        "}\n"
                        "export class Weird { valueOf = 1; toString = 2; }\n"
                    ),
                    "hproto",
                    False,
                )
            ]
        )
        self.assertEqual(irs[0].status, "ok")
        self.assertEqual(irs[0].error, None)

    def test_ts_typechecker_positive_and_negative_soundness(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _ts_repo(
                {
                    ".butterfly/config.json": json.dumps(
                        {"schema_version": 1, "languages": ["python", "typescript", "javascript"]}
                    ),
                    "src/impl.ts": (
                        "export function formatValue(x: number): string;\n"
                        "export function formatValue(x: number, upper: boolean): string;\n"
                        "export function formatValue(x: number, upper?: boolean): string {\n"
                        "  return upper ? String(x).toUpperCase() : String(x);\n"
                        "}\n"
                        "export class Formatter {\n"
                        "  apply(v: number): string {\n"
                        "    return formatValue(v);\n"
                        "  }\n"
                        "}\n"
                        "export function makeFormatter(): Formatter {\n"
                        "  return new Formatter();\n"
                        "}\n"
                        "export interface Runner { run(): void; }\n"
                        "export class Alpha { execute(): void {} secret(): void {} }\n"
                        "export class Beta { execute(): void {} }\n"
                    ),
                    "src/barrel.ts": "export * from './impl';\n",
                    "src/entry.ts": (
                        "import * as api from './barrel';\n"
                        "import type { Runner, Alpha, Beta } from './barrel';\n"
                        "export function runPositive(cb?: () => string): string {\n"
                        "  function nestedCheck(): string {\n"
                        "    return api.formatValue(42, true);\n"
                        "  }\n"
                        "  const chained = api.makeFormatter().apply(7);\n"
                        "  const opt = cb?.();\n"
                        "  return nestedCheck() + chained + (opt || '');\n"
                        "}\n"
                        "export function runNegative(runner: Runner, u: Alpha | Beta, dyn: any, fnParam: (n: number) => void): void {\n"
                        "  runner.run();\n"
                        "  u.execute();\n"
                        "  dyn.secret();\n"
                        "  fnParam(1);\n"
                        "}\n"
                    ),
                },
                Path(td),
            )
            analysis = engine.analyze_repository(str(repo), mode="working-tree", use_cache=False)
            g = analysis.build_new.graph
            edges_from_to = {
                (g.nodes[e.src].qualname, g.nodes[e.dst].qualname)
                for e in g.edges.values()
                if e.kind.value == "calls"
            }
            # Positive targets resolved accurately across barrel, overloads, chained return type, nested function
            self.assertIn(("src.entry.runPositive", "src.entry.runPositive.nestedCheck"), edges_from_to)
            self.assertIn(("src.entry.runPositive.nestedCheck", "src.impl.formatValue"), edges_from_to)
            self.assertIn(("src.entry.runPositive", "src.impl.makeFormatter"), edges_from_to)
            self.assertIn(("src.entry.runPositive", "src.impl.Formatter.apply"), edges_from_to)

            # Negative / unsound targets must NEVER fabricate call edges
            neg_targets = {dst for src, dst in edges_from_to if src == "src.entry.runNegative"}
            self.assertNotIn("src.impl.Alpha.execute", neg_targets)
            self.assertNotIn("src.impl.Beta.execute", neg_targets)
            self.assertNotIn("src.impl.Alpha.secret", neg_targets)
            self.assertEqual(neg_targets, set())

    def test_ts_checker_fallback_and_barrel_reexport_diff_and_ci_yaml_neutrality(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _ts_repo(
                {
                    ".butterfly/config.json": json.dumps(
                        {"schema_version": 1, "languages": ["python", "typescript", "javascript"]}
                    ),
                    ".github/workflows/ci.yml": "name: CI\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
                    "src/internal.ts": (
                        "export interface PublicOpts { readonly flag: boolean; }\n"
                        "export interface ExtraDraft { readonly extra: number; }\n"
                        "export class Box {\n"
                        "  constructor(public v: number) {}\n"
                        "  readVal(): number { return this.v; }\n"
                        "}\n"
                        "export function makeInferredBox() {\n"
                        "  return new Box(1);\n"
                        "}\n"
                        "export function ping(): number { return 7; }\n"
                        "export const apiBag = { ping };\n"
                    ),
                    "src/index.ts": "export { PublicOpts, Box, makeInferredBox, apiBag } from './internal';\n",
                    "src/consumer.ts": (
                        "import { makeInferredBox, apiBag } from './index';\n"
                        "export function consume(): number {\n"
                        "  const b = makeInferredBox();\n"
                        "  return b.readVal() + apiBag.ping();\n"
                        "}\n"
                    ),
                },
                Path(td),
            )
            # Modify CI workflow only and add barrel re-export
            (repo / ".github" / "workflows" / "ci.yml").write_text(
                "name: CI\non: [push, pull_request]\njobs:\n  test:\n    runs-on: macos-latest\n",
                encoding="utf-8",
            )
            (repo / "src" / "index.ts").write_text(
                "export { PublicOpts, ExtraDraft, Box, makeInferredBox, apiBag } from './internal';\n",
                encoding="utf-8",
            )
            commit_all(repo, "update ci workflow and add barrel reexport")

            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            changes = analysis.change_set.changes
            changed_quals = {(c.qualname, c.category) for c in changes}
            # Barrel re-export change must emit module signature_changed & consumer import edge must exist
            self.assertIn(("src", "signature_changed"), changed_quals)
            import_edges = {
                (analysis.build_new.graph.nodes[e.src].qualname, analysis.build_new.graph.nodes[e.dst].qualname)
                for e in analysis.build_new.graph.edges.values()
                if e.kind.value == "imports"
            }
            self.assertIn(("src.consumer", "src"), import_edges)
            # GitHub workflow YAML keys must NOT pollute semantic config_key diffs
            self.assertFalse(any(c.node_kind == "config_key" for c in changes))
            # TypeScript compiler checker fallback must resolve inferred-return method and object-bag call
            edges = analysis.build_new.graph.edges.values()
            checker_methods = {
                (analysis.build_new.graph.nodes[e.src].qualname, analysis.build_new.graph.nodes[e.dst].qualname, e.method)
                for e in edges
                if e.kind.value == "calls"
            }
            self.assertIn(("src.consumer.consume", "src.internal.Box.readVal", "ts_typechecker"), checker_methods)
            self.assertIn(("src.consumer.consume", "src.internal.ping", "ts_typechecker"), checker_methods)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
