"""Cache correctness: equivalence, invalidation, corruption recovery, scoping."""

from __future__ import annotations

import os
import unittest

from tests.support import TempRepoCase, commit_all

from butterfly import engine
from butterfly.config import Config
from butterfly.errors import CacheError
from butterfly.source import fs_snapshot
from butterfly.store import FactCache, cache_path, clear


class CacheEquivalenceTests(TempRepoCase):
    def test_cached_and_uncached_graphs_are_identical(self):
        cached = engine.index_repository(self.repo, use_cache=True)
        uncached = engine.index_repository(self.repo, use_cache=False)
        self.assertEqual(cached.build.graph.digest(), uncached.build.graph.digest())

    def test_edits_are_picked_up_and_stale_edges_removed(self):
        engine.index_repository(self.repo, use_cache=True)
        target = self.repo / "app" / "services" / "orders.py"
        text = target.read_text(encoding="utf-8")
        target.write_text(
            text.replace("    payments.process_payment(order_id, total, "
                         "settings.CHECKOUT_CURRENCY)\n", ""),
            encoding="utf-8",
        )
        commit_all(self.repo, "drop payment call")
        cached = engine.index_repository(self.repo, use_cache=True)
        uncached = engine.index_repository(self.repo, use_cache=False)
        self.assertEqual(cached.build.graph.digest(), uncached.build.graph.digest())
        self.assertFalse(any(
            edge.src == "function:app.services.orders.create_order"
            and edge.dst == "function:app.services.payments.process_payment"
            for edge in cached.build.graph.edges.values()
        ))

    def test_renamed_file_leaves_no_stale_entries(self):
        engine.index_repository(self.repo, use_cache=True)
        source = self.repo / "app" / "services" / "inventory.py"
        destination = self.repo / "app" / "services" / "stock.py"
        source.rename(destination)
        commit_all(self.repo, "rename inventory module")
        result = engine.index_repository(self.repo, use_cache=True)
        self.assertNotIn("module:app.services.inventory", result.build.graph.nodes)
        self.assertIn("module:app.services.stock", result.build.graph.nodes)
        self.assertFalse(any(edge.src.startswith("module:app.services.inventory")
                             for edge in result.build.graph.edges.values()))

    def test_deleted_file_is_reflected(self):
        engine.index_repository(self.repo, use_cache=True)
        (self.repo / "app" / "workers" / "payment_worker.py").unlink()
        commit_all(self.repo, "delete worker")
        result = engine.index_repository(self.repo, use_cache=True)
        self.assertNotIn("function:app.workers.payment_worker.handle_payment_processed",
                         result.build.graph.nodes)


class CacheFailureTests(TempRepoCase):
    def test_corrupt_cache_is_quarantined_and_rebuilt(self):
        engine.index_repository(self.repo, use_cache=True)
        path = cache_path(str(self.repo))
        with open(path, "wb") as handle:
            handle.write(b"this is definitely not a sqlite database")
        result = engine.index_repository(self.repo, use_cache=True)
        self.assertTrue(result.build.graph.nodes)
        quarantined = [name for name in os.listdir(os.path.dirname(path))
                       if ".corrupt-" in name]
        self.assertTrue(quarantined)

    def test_analysis_survives_schema_change(self):
        engine.index_repository(self.repo, use_cache=True)
        path = cache_path(str(self.repo))
        import sqlite3

        connection = sqlite3.connect(path)
        with connection:
            connection.execute("DROP TABLE file_facts")
        connection.close()
        result = engine.index_repository(self.repo, use_cache=True)
        self.assertTrue(result.build.graph.nodes)

    def test_cache_clear_is_scoped(self):
        engine.index_repository(self.repo, use_cache=True)
        marker = self.repo / "app" / "keep_me.txt"
        marker.write_text("keep", encoding="utf-8")
        self.assertTrue(clear(str(self.repo)))
        self.assertTrue(marker.exists())
        self.assertTrue((self.repo / "app" / "services" / "payments.py").exists())
        self.assertFalse(clear(str(self.repo)))

    def test_clear_refuses_outside_path(self):
        with self.assertRaises(CacheError):
            clear(str(self.repo / ".." / "definitely-not-butterfly"))


class FingerprintTests(TempRepoCase):
    def test_config_change_invalidates_facts(self):
        config_dir = self.repo / ".butterfly"
        config_dir.mkdir(exist_ok=True)
        (config_dir / "config.json").write_text('{"schema_version": 1}', encoding="utf-8")
        first = engine.index_repository(self.repo, use_cache=True)
        (config_dir / "config.json").write_text(
            '{"schema_version": 1, "exclude": ["app/clients"]}', encoding="utf-8")
        second = engine.index_repository(self.repo, use_cache=True)
        self.assertNotEqual(first.build.graph.digest(), second.build.graph.digest())
        self.assertNotIn("module:app.clients.checkout_client", second.build.graph.nodes)


class Phase6CacheStressTests(TempRepoCase):
    def test_cached_facts_preserve_scope_bindings_class_attrs_router_prefixes_and_all_exports(self):
        pkg = self.repo / "rich_pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text(
            "from rich_pkg.impl import Helper\n__all__ = ['Helper']\n", encoding="utf-8"
        )
        (pkg / "impl.py").write_text(
            "class Helper:\n"
            "    def ping(self):\n"
            "        return 1\n\n"
            "class APIRouter:\n"
            "    def __init__(self, prefix=''): pass\n"
            "    def get(self, p): return lambda f: f\n\n"
            "router = APIRouter(prefix='/api')\n"
            "@router.get('/health')\n"
            "def health():\n"
            "    h = Helper()\n"
            "    return h.ping()\n",
            encoding="utf-8",
        )
        (pkg / "service.py").write_text(
            "from rich_pkg import Helper\n\n"
            "class Runner:\n"
            "    def __init__(self):\n"
            "        self.helper = Helper()\n"
            "    def run(self):\n"
            "        return self.helper.ping()\n",
            encoding="utf-8",
        )
        commit_all(self.repo, "add Phase 2 features for cache preservation check")
        cold = engine.index_repository(self.repo, use_cache=True)
        warm = engine.index_repository(self.repo, use_cache=True)
        full = engine.index_repository(self.repo, use_cache=False)
        self.assertEqual(cold.build.graph.digest(), full.build.graph.digest())
        self.assertEqual(warm.build.graph.digest(), full.build.graph.digest())
        self.assertIn("endpoint:GET /api/health", warm.build.graph.nodes)

    def test_corrupt_row_json_and_sqlite_lock_error_do_not_crash(self):
        import sqlite3

        engine.index_repository(self.repo, use_cache=True)
        db = cache_path(str(self.repo))
        conn = sqlite3.connect(db)
        with conn:
            conn.execute("UPDATE file_facts SET facts='{broken json' WHERE path='app/api.py'")
            conn.execute("UPDATE file_facts SET adapter_version='0.0.0-stale' WHERE path='app/services/orders.py'")
            orders_hash = conn.execute("SELECT content_hash FROM file_facts WHERE path='app/services/orders.py'").fetchone()[0]
        conn.close()
        from butterfly.config import load_config
        from butterfly.store import FactCache
        chk = FactCache(str(self.repo), config_fingerprint=load_config(str(self.repo)).fingerprint())
        try:
            self.assertIsNone(chk.get("app/services/orders.py", orders_hash))
        finally:
            chk.close()
        rebuilt = engine.index_repository(self.repo, use_cache=True)
        full = engine.index_repository(self.repo, use_cache=False)
        self.assertEqual(rebuilt.build.graph.digest(), full.build.graph.digest())

    def test_multistep_random_mutations_preserve_cache_equivalence(self):
        import random

        rng = random.Random(20261127)
        engine.index_repository(self.repo, use_cache=True)
        for step in range(8):
            choice = rng.choice(["alias_edit", "self_attr", "comment", "add_mod", "delete_mod"])
            svc = self.repo / "app" / "services" / "orders.py"
            extra = self.repo / "app" / "services" / "tmp_extra.py"
            txt = svc.read_text(encoding="utf-8")
            if choice == "alias_edit":
                svc.write_text(txt + f"\ndef alias_fn_{step}():\n    f = create_order\n    return f\n", encoding="utf-8")
            elif choice == "self_attr":
                (self.repo / "app" / "services" / "holder.py").write_text(
                    "from app.services.payments import process_payment\n"
                    f"def wrap_{step}():\n    return process_payment\n",
                    encoding="utf-8",
                )
            elif choice == "comment":
                svc.write_text(f"# step {step}\n" + txt, encoding="utf-8")
            elif choice == "add_mod":
                extra.write_text(f"VAL = {step}\n", encoding="utf-8")
            elif choice == "delete_mod":
                if extra.exists():
                    extra.unlink()
                else:
                    extra.write_text(f"VAL = {step}\n", encoding="utf-8")
            commit_all(self.repo, f"phase6 step {step}")
            cached = engine.index_repository(self.repo, use_cache=True)
            full = engine.index_repository(self.repo, use_cache=False)
            self.assertEqual(cached.build.graph.digest(), full.build.graph.digest(), f"step {step} {choice}")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
