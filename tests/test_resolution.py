"""Resolution correctness: namespaces, aliases, shadowing, dynamic constructs."""

from __future__ import annotations

import unittest

from tests.support import ROOT  # noqa: F401

from butterfly.config import Config
from butterfly.model import EdgeKind, NodeKind
from butterfly.resolve import build_graph
from butterfly.source import Snapshot
from butterfly.util import sha256_text

CONFIG = Config()


def snapshot(files: dict[str, str], label: str = "test") -> Snapshot:
    from butterfly.discovery import DiscoveredFile

    entries = []
    data = {}
    for path, text in sorted(files.items()):
        encoded = text.encode("utf-8")
        entries.append(
            DiscoveredFile(path, len(encoded), sha256_text(text), "python", "analyzed", "")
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


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
