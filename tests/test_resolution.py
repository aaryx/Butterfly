"""Resolution correctness: namespaces, aliases, shadowing, dynamic constructs."""

from __future__ import annotations

import unittest

from tests.support import ROOT  # noqa: F401

from butterfly.config import Config
from butterfly.impact import analyze as analyze_impact
from butterfly.model import Confidence, ConsequenceKind, EdgeKind, NodeKind, Resolution
from butterfly.resolve import build_graph
from butterfly.semdiff import compute_changes
from butterfly.source import Snapshot
from butterfly.util import sha256_text

CONFIG = Config()


def snapshot(files: dict[str, str], label: str = "test") -> Snapshot:
    from butterfly.discovery import DiscoveredFile

    entries = []
    data = {}
    for path, text in sorted(files.items()):
        encoded = text.encode("utf-8")
        lower = path.lower()
        lang = "config-json" if lower.endswith(".json") else "python"
        entries.append(
            DiscoveredFile(path, len(encoded), sha256_text(text), lang, "analyzed", "")
        )
        data[path] = encoded
    return Snapshot(label=label, snapshot_id="snap:test-" + label, files=data, entries=entries)


def build(files: dict[str, str]):
    return build_graph(snapshot(files))


def edges(result, kind: EdgeKind | None = None):
    return {
        (e.src, e.kind.value, e.dst) for e in result.graph.edges.values()
        if kind is None or e.kind is kind
    }


class NamespaceTests(unittest.TestCase):
    def test_same_name_in_different_modules_is_not_merged(self):
        result = build({
            "pkg/__init__.py": "",
            "pkg/a.py": "def helper():\n    return 1\n",
            "pkg/b.py": "def helper():\n    return 2\n",
            "pkg/use_a.py": "from pkg.a import helper\n\n\ndef run():\n    return helper()\n",
        })
        self.assertIn("function:pkg.a.helper", result.graph.nodes)
        self.assertIn("function:pkg.b.helper", result.graph.nodes)
        self.assertIn(
            ("function:pkg.use_a.run", "calls", "function:pkg.a.helper"),
            edges(result, EdgeKind.CALLS),
        )

    def test_alias_binding_resolves_to_original(self):
        result = build({
            "app/__init__.py": "",
            "app/pay.py": "def charge():\n    return True\n",
            "app/api.py": "from app.pay import charge as take_money\n\n\ndef go():\n    return take_money()\n",
        })
        self.assertIn(
            ("function:app.api.go", "calls", "function:app.pay.charge"),
            edges(result, EdgeKind.CALLS),
        )

    def test_module_alias_attribute_call(self):
        result = build({
            "app/__init__.py": "",
            "app/db.py": "def execute(q):\n    return q\n",
            "app/svc.py": "from app import db\n\n\ndef run():\n    return db.execute('SELECT 1')\n",
        })
        self.assertIn(("function:app.svc.run", "calls", "function:app.db.execute"),
                      edges(result, EdgeKind.CALLS))

    def test_relative_import_resolves(self):
        result = build({
            "app/__init__.py": "",
            "app/services/__init__.py": "",
            "app/services/payments.py": "def charge():\n    return 1\n",
            "app/services/orders.py":
                "from .payments import charge\n\n\ndef create():\n    return charge()\n",
        })
        self.assertIn(
            ("function:app.services.orders.create", "calls",
             "function:app.services.payments.charge"),
            edges(result, EdgeKind.CALLS),
        )

    def test_shadowed_name_does_not_create_edge(self):
        result = build({
            "app/__init__.py": "",
            "app/clock.py": "def now():\n    return 0\n",
            "app/svc.py":
                "from app.clock import now\n\n\ndef run(now):\n    return now()\n",
        })
        self.assertNotIn(
            ("function:app.svc.run", "calls", "function:app.clock.now"),
            edges(result, EdgeKind.CALLS),
        )
        categories = {record["category"] for record in result.unresolved}
        self.assertIn("local_binding", categories)

    def test_inherited_method_resolves(self):
        result = build({
            "app/__init__.py": "",
            "app/base.py": "class Base:\n    def run(self):\n        return 1\n",
            "app/impl.py":
                "from app.base import Base\n\n\nclass Impl(Base):\n"
                "    def go(self):\n        return self.run()\n",
        })
        self.assertIn(("method:app.impl.Impl.go", "calls", "method:app.base.Base.run"),
                      edges(result, EdgeKind.CALLS))
        self.assertIn(("class:app.impl.Impl", "inherits", "class:app.base.Base"),
                      edges(result, EdgeKind.INHERITS))


class UnresolvedTests(unittest.TestCase):
    def test_dynamic_import_is_reported(self):
        result = build({
            "app.py":
                "import importlib\n\n\ndef load(name):\n    return importlib.import_module(name)\n",
        })
        categories = {record["category"] for record in result.unresolved}
        self.assertIn("dynamic_import", categories)
        blocking = [r for r in result.unresolved if r["category"] == "dynamic_import"][0]
        self.assertTrue(blocking["blocking"])

    def test_getattr_is_reported(self):
        result = build({
            "app.py": "def pick(module, name):\n    return getattr(module, name)\n",
        })
        self.assertIn("dynamic_dispatch", {r["category"] for r in result.unresolved})

    def test_missing_import_is_reported_not_guessed(self):
        result = build({
            "app.py": "from app.services import payments\n\n\ndef go():\n    return payments.charge()\n",
        })
        categories = {r["category"] for r in result.unresolved}
        self.assertIn("unresolved_import", categories)
        self.assertFalse(any(e.kind is EdgeKind.CALLS for e in result.graph.edges.values()))

    def test_parse_error_is_partial_not_fatal(self):
        result = build({
            "broken.py": "def nope(:\n    pass\n",
            "ok.py": "def fine():\n    return 1\n",
        })
        self.assertEqual(len(result.parse_errors), 1)
        self.assertIn("function:ok.fine", result.graph.nodes)
        self.assertEqual(result.graph.nodes["function:ok.fine"].kind, NodeKind.FUNCTION)

    def test_ambiguous_attribute_is_not_confirmed(self):
        result = build({
            "app.py":
                "def run(obj):\n    return obj.save()\n\n\n"
                "class A:\n    def save(self):\n        return 1\n",
        })
        categories = {r["category"] for r in result.unresolved}
        self.assertTrue(categories & {"local_binding", "unknown_base"})
        self.assertFalse(any(e.kind is EdgeKind.CALLS for e in result.graph.edges.values()))


class CrossLayerTests(unittest.TestCase):
    def test_endpoint_sql_event_config_links(self):
        result = build({
            "app/__init__.py": "",
            "app/config.py":
                "class Settings:\n    def __init__(self):\n        self.API_KEY = 'x'\n\n\n"
                "settings = Settings()\n",
            "app/db.py": "def execute(q):\n    return q\n",
            "app/events.py": "class Bus:\n    def publish(self, topic):\n        return topic\n\n\nbus = Bus()\n",
            "app/api.py":
                "from app.config import settings\nfrom app.db import execute\n"
                "from app.events import bus\n\n\ndef route(path):\n    def deco(fn):\n        return fn\n    return deco\n\n\n"
                "@route('/checkout')\n"
                "def checkout():\n    execute('INSERT INTO orders (id) VALUES (1)')\n"
                "    bus.publish('order.created')\n    return settings.API_KEY\n",
        })
        found = edges(result)
        self.assertTrue(any(kind == "exposes_api" for _s, kind, _d in found))
        self.assertTrue(any(kind == "writes" and "table:orders" in dst for _s, kind, dst in found))
        self.assertTrue(any(kind == "publishes" and "event:order.created" in dst
                            for _s, kind, dst in found))
        # settings.API_KEY is a declared config key, so the read is inferred, not invented.
        self.assertIn("config_key:API_KEY", result.graph.nodes)


class LexicalScopeTests(unittest.TestCase):
    def test_nested_function_and_closure_calls_are_extracted(self):
        result = build({
            "app.py": (
                "def target():\n"
                "    return 1\n\n"
                "def outer():\n"
                "    def inner():\n"
                "        return target()\n"
                "    return inner()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertIn(("function:app.outer", "calls", "function:app.outer.inner"), found)
        self.assertIn(("function:app.outer.inner", "calls", "function:app.target"), found)

    def test_nonlocal_does_not_leak_to_module_global_adversarial(self):
        result = build({
            "app.py": (
                "def handler():\n"
                "    return 'module'\n\n"
                "def outer(flag):\n"
                "    handler = None\n"
                "    def inner():\n"
                "        nonlocal handler\n"
                "        return handler()\n"
                "    return inner()\n"
            ),
        })
        self.assertNotIn(
            ("function:app.outer.inner", "calls", "function:app.handler"),
            edges(result, EdgeKind.CALLS),
        )

    def test_global_resolves_to_module_symbol(self):
        result = build({
            "app.py": (
                "def helper():\n"
                "    return 42\n\n"
                "def outer():\n"
                "    def inner():\n"
                "        global helper\n"
                "        return helper()\n"
                "    return inner()\n"
            ),
        })
        self.assertIn(
            ("function:app.outer.inner", "calls", "function:app.helper"),
            edges(result, EdgeKind.CALLS),
        )

    def test_comprehension_target_does_not_shadow_outer_call(self):
        result = build({
            "app.py": (
                "def item():\n"
                "    return 1\n\n"
                "def run(values):\n"
                "    mapped = [item for item in values]\n"
                "    return item(), mapped\n"
            ),
        })
        self.assertIn(
            ("function:app.run", "calls", "function:app.item"),
            edges(result, EdgeKind.CALLS),
        )


class ModuleSemanticsTests(unittest.TestCase):
    def test_explicit_reexport_and_deep_dotted_chain(self):
        result = build({
            "pkg/__init__.py": "from .sub.core import Service\n",
            "pkg/sub/__init__.py": "",
            "pkg/sub/core.py": (
                "class Service:\n"
                "    def run(self):\n"
                "        return 1\n"
            ),
            "consumer.py": (
                "from pkg import Service\n"
                "import pkg.sub.core\n\n"
                "def use():\n"
                "    Service.run(None)\n"
                "    return pkg.sub.core.Service.run(None)\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertIn(("function:consumer.use", "calls", "method:pkg.sub.core.Service.run"), found)

    def test_star_import_is_recorded_as_blocking_star_import(self):
        result = build({
            "pkg/__init__.py": "",
            "pkg/a.py": "def f():\n    return 1\n",
            "pkg/b.py": "from pkg.a import *\n\ndef g():\n    return f()\n",
        })
        cats = {r["category"]: r["blocking"] for r in result.unresolved}
        self.assertIn("star_import", cats)
        self.assertTrue(cats["star_import"])
        self.assertNotIn(("function:pkg.b.g", "calls", "function:pkg.a.f"), edges(result, EdgeKind.CALLS))


class AssignmentAndOOPTests(unittest.TestCase):
    def test_local_aliases_and_constructor_receiver_and_callable(self):
        result = build({
            "pkg/__init__.py": "",
            "pkg/svc.py": (
                "def helper():\n"
                "    return 1\n\n"
                "class Worker:\n"
                "    def execute(self):\n"
                "        return 2\n\n"
                "class CallableTask:\n"
                "    def __call__(self):\n"
                "        return 3\n"
            ),
            "pkg/caller.py": (
                "from pkg import svc as mod_alias\n"
                "from pkg.svc import helper, Worker, CallableTask\n\n"
                "def go():\n"
                "    fn = helper\n"
                "    m = mod_alias\n"
                "    w = Worker()\n"
                "    t = CallableTask()\n"
                "    return fn() + m.helper() + w.execute() + t()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertIn(("function:pkg.caller.go", "calls", "function:pkg.svc.helper"), found)
        self.assertIn(("function:pkg.caller.go", "calls", "method:pkg.svc.Worker.execute"), found)
        self.assertIn(("function:pkg.caller.go", "calls", "method:pkg.svc.CallableTask.__call__"), found)

    def test_reassigned_import_and_unknown_factory_and_conditional_branch_adversarial(self):
        result = build({
            "app.py": (
                "def orig():\n"
                "    return 1\n\n"
                "def replacement():\n"
                "    return 2\n\n"
                "class A:\n"
                "    def run(self):\n"
                "        return 1\n\n"
                "class B:\n"
                "    def run(self):\n"
                "        return 2\n\n"
                "def make_unknown():\n"
                "    return A()\n\n"
                "def test_cases(flag):\n"
                "    fn = orig\n"
                "    fn = replacement\n"
                "    x = make_unknown()\n"
                "    if flag:\n"
                "        y = A()\n"
                "    else:\n"
                "        y = B()\n"
                "    return fn(), x.run(), y.run()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertNotIn(("function:app.test_cases", "calls", "function:app.orig"), found)
        self.assertNotIn(("function:app.test_cases", "calls", "method:app.A.run"), found)
        self.assertNotIn(("function:app.test_cases", "calls", "method:app.B.run"), found)
        ambig = [r for r in result.unresolved if r["category"] == "ambiguous_receiver"]
        self.assertEqual(len(ambig), 2)  # fn (orig vs replacement) and y.run (A.run vs B.run)
        self.assertIn("local_binding", {r["category"] for r in result.unresolved})

    def test_two_classes_same_method_and_super_and_instance_attr(self):
        result = build({
            "app.py": (
                "class Repo:\n"
                "    def save(self):\n"
                "        return 1\n\n"
                "class Other:\n"
                "    def save(self):\n"
                "        return 2\n\n"
                "class Base:\n"
                "    def process(self):\n"
                "        return 10\n\n"
                "class Child(Base):\n"
                "    def __init__(self):\n"
                "        self.repo = Repo()\n\n"
                "    def process(self):\n"
                "        self.repo.save()\n"
                "        return super().process()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertIn(("method:app.Child.process", "calls", "method:app.Repo.save"), found)
        self.assertIn(("method:app.Child.process", "calls", "method:app.Base.process"), found)
        self.assertNotIn(("method:app.Child.process", "calls", "method:app.Other.save"), found)


class AnnotationAndFrameworkTests(unittest.TestCase):
    def test_type_annotation_creates_inferred_edge_and_potential_consequence(self):
        base_files = {
            "app.py": (
                "class PaymentService:\n"
                "    def charge(self, amount):\n"
                "        return amount\n\n"
                "def checkout(svc: PaymentService):\n"
                "    return svc.charge(100)\n"
            ),
        }
        head_files = {
            "app.py": (
                "class PaymentService:\n"
                "    def charge(self, amount, currency='USD'):\n"
                "        return amount\n\n"
                "def checkout(svc: PaymentService):\n"
                "    return svc.charge(100)\n"
            ),
        }
        old_b = build(base_files)
        new_b = build(head_files)
        call_edges = [
            e for e in new_b.graph.edges.values()
            if e.kind is EdgeKind.CALLS and e.src == "function:app.checkout"
            and e.dst == "method:app.PaymentService.charge"
        ]
        self.assertEqual(len(call_edges), 1)
        self.assertEqual(call_edges[0].resolution, Resolution.INFERRED)
        self.assertEqual(call_edges[0].confidence, Confidence.HEURISTIC)
        changes = compute_changes(old_b.graph, new_b.graph)
        report = analyze_impact(old_b.graph, new_b.graph, changes)
        checkout_finding = [f for f in report.findings if f.affected.id == "function:app.checkout"][0]
        self.assertEqual(checkout_finding.consequence, ConsequenceKind.POTENTIAL)

    def test_union_annotation_is_not_guessed(self):
        result = build({
            "app.py": (
                "class A:\n"
                "    def run(self): return 1\n"
                "class B:\n"
                "    def run(self): return 2\n"
                "def go(x: A | B):\n"
                "    return x.run()\n"
            ),
        })
        self.assertFalse(any(e.kind is EdgeKind.CALLS for e in result.graph.edges.values()))

    def test_router_prefix_multimethod_and_settings_class_attributes(self):
        result = build({
            "cfg.py": (
                "class AppSettings:\n"
                "    API_SECRET: str = 'dev'\n"
            ),
            "routes.py": (
                "class APIRouter:\n"
                "    def __init__(self, prefix=''): pass\n"
                "    def route(self, path, methods=None): return lambda fn: fn\n\n"
                "router = APIRouter(prefix='/v1')\n\n"
                "@router.route('/items', methods=['GET', 'POST'])\n"
                "def items():\n"
                "    return []\n"
            ),
        })
        self.assertIn("config_key:API_SECRET", result.graph.nodes)
        self.assertIn("endpoint:GET /v1/items", result.graph.nodes)
        self.assertIn("endpoint:POST /v1/items", result.graph.nodes)

    def test_dynamic_framework_call_is_not_counted_as_resolved_call_edge(self):
        result = build({
            "client.py": (
                "import requests\n\n"
                "def call_dyn(path):\n"
                "    return requests.post(f'https://example.com/{path}')\n"
            ),
        })
        self.assertEqual(result.coverage["call_edges"], 0)
        self.assertEqual(result.coverage["call_unresolved_blocking"], 1)

    def test_openapi_only_endpoint_links_consumer_before_call_resolution(self):
        result = build({
            "openapi.json": (
                '{"openapi":"3.0.3","paths":{"/tokens":{"delete":{"responses":{"204":{"description":"ok"}}}}}}'
            ),
            "client.py": (
                "import requests\n\n"
                "def revoke():\n"
                "    return requests.delete('https://auth.internal/tokens')\n"
            ),
        })
        self.assertIn(("function:client.revoke", "consumes_api", "endpoint:DELETE /tokens"),
                      edges(result, EdgeKind.CONSUMES_API))
        self.assertFalse(any(u["category"] == "unmatched_api_consumer" for u in result.unresolved))

    def test_from_dot_import_submodule_resolves(self):
        result = build({
            "pkg/__init__.py": "VERSION = '1'\n",
            "pkg/util.py": "def helper():\n    return 1\n",
            "pkg/main.py": "from . import util\ndef run():\n    return util.helper()\n",
        })
        self.assertIn(("function:pkg.main.run", "calls", "function:pkg.util.helper"),
                      edges(result, EdgeKind.CALLS))
        self.assertIn(("module:pkg.main", "imports", "module:pkg.util"),
                      edges(result, EdgeKind.IMPORTS))

    def test_outer_parameter_shadow_does_not_leak_to_module_alias_and_self_attr_ambiguity(self):
        result = build({
            "app.py": (
                "def real_fn(): return 1\n"
                "helper = real_fn\n\n"
                "def outer(helper):\n"
                "    def inner():\n"
                "        return helper()\n"
                "    return inner()\n\n"
                "class A:\n    def send(self): return 1\n"
                "class B:\n    def send(self): return 2\n"
                "class Svc:\n"
                "    def __init__(self, fast):\n"
                "        if fast:\n"
                "            self.client = A()\n"
                "        else:\n"
                "            self.client = B()\n"
                "    def go(self):\n"
                "        return self.client.send()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertNotIn(("function:app.outer.inner", "calls", "function:app.real_fn"), found)
        ambig = [u for u in result.unresolved if u["category"] == "ambiguous_receiver"]
        self.assertTrue(any(u["enclosing"] == "method:app.Svc.go" or "Svc.go" in u["enclosing"] for u in ambig))

    def test_del_in_outer_scope_kills_m03_module_leak(self):
        result = build({
            "app.py": (
                "def helper():\n    return 1\n\n"
                "def outer():\n"
                "    if False:\n"
                "        del helper\n"
                "    def inner():\n"
                "        return helper()\n"
                "    return inner()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertNotIn(("function:app.outer.inner", "calls", "function:app.helper"), found)


class Phase2ConditionalAndChainedTests(unittest.TestCase):
    def test_ifexp_constant_vs_unknown_nested_and_unsupported_branches(self):
        result = build({
            "app.py": (
                "def primary(): return 1\n"
                "def fallback(): return 2\n"
                "def third(): return 3\n\n"
                "def go(cond, c2):\n"
                "    static_t = primary if True else fallback\n"
                "    static_f = primary if (not True) else fallback\n"
                "    dyn = primary if cond else fallback\n"
                "    nested = primary if cond else (fallback if c2 else third)\n"
                "    unsup = primary if cond else (lambda: 9)\n"
                "    static_t()\n"
                "    static_f()\n"
                "    dyn()\n"
                "    nested()\n"
                "    unsup()\n"
                "    (primary if cond else fallback)()\n"
            ),
        })
        ambig = [u for u in result.unresolved if u["category"] == "ambiguous_receiver"]
        # dyn, nested, and inline IfExp all emit ambiguous_receiver with exact candidate sets
        cand_sets = [set(u["candidates"]) for u in ambig]
        self.assertIn({"function:app.primary", "function:app.fallback"}, cand_sets)
        self.assertIn({"function:app.primary", "function:app.fallback", "function:app.third"}, cand_sets)
        # No arbitrary confirmed call edges for dyn / nested / unsup; yes wait: static_t & static_f both resolve on same line/func
        call_pairs = edges(result, EdgeKind.CALLS)
        self.assertIn(("function:app.go", "calls", "function:app.primary"), call_pairs)
        self.assertIn(("function:app.go", "calls", "function:app.fallback"), call_pairs)
        self.assertNotIn(("function:app.go", "calls", "function:app.third"), call_pairs)

    def test_chained_constructor_calls_custom_new_and_factory_guards(self):
        result = build({
            "engine.py": (
                "def deco(cls): return cls\n\n"
                "class Base:\n"
                "    def base_run(self): return 1\n\n"
                "@deco\n"
                "class Runner(Base):\n"
                "    def execute(self): return 2\n\n"
                "class CustomNew:\n"
                "    def __new__(cls): return super().__new__(cls)\n"
                "    def build(self): return 3\n\n"
                "class Distractor:\n"
                "    def execute(self): return 99\n"
            ),
            "app.py": (
                "import engine\n"
                "from engine import Runner, CustomNew\n\n"
                "def unknown_factory():\n"
                "    return object()\n\n"
                "def typed_factory() -> Runner:\n"
                "    return Runner()\n\n"
                "def test_all():\n"
                "    Alias = Runner\n"
                "    Runner().execute()\n"
                "    engine.Runner().base_run()\n"
                "    Alias().execute()\n"
                "    CustomNew().build()\n"
                "    typed_factory().execute()\n"
                "    unknown_factory().execute()\n"
            ),
        })
        found = edges(result, EdgeKind.CALLS)
        self.assertIn(("function:app.test_all", "calls", "method:engine.Runner.execute"), found)
        self.assertIn(("function:app.test_all", "calls", "method:engine.Base.base_run"), found)
        self.assertIn(("function:app.test_all", "calls", "method:engine.CustomNew.build"), found)
        self.assertNotIn(("function:app.test_all", "calls", "method:engine.Distractor.execute"), found)
        # CustomNew & typed_factory edges must stay INFERRED (heuristic), never confirmed RESOLVED
        for edge in result.graph.edges.values():
            if edge.src == "function:app.test_all" and edge.dst in (
                "method:engine.CustomNew.build",
                "method:engine.Runner.execute",
            ):
                if edge.method in ("custom_new_constructor", "factory_return_annotation"):
                    self.assertEqual(edge.resolution, Resolution.INFERRED)
                    self.assertEqual(edge.confidence, Confidence.HEURISTIC)
        # unknown_factory().execute() stays unresolved without guessing Distractor.execute
        self.assertTrue(any(
            u["path"] == "app.py" and u["line"] == 17 and u["category"] == "local_binding"
            for u in result.unresolved
        ))

    def test_self_referential_module_and_local_aliases_do_not_recurse(self):
        result = build({
            "app.py": (
                "mod = 'x'\n"
                "mod = mod.replace('x', 'y')\n"
                "a = b\n"
                "b = a\n\n"
                "def helper():\n"
                "    x = x.strip()\n"
                "    return x\n"
            ),
        })
        self.assertIn("module:app", result.graph.nodes)
        self.assertIn("function:app.helper", result.graph.nodes)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
