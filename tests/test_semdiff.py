"""Semantic diff classification."""

from __future__ import annotations

import unittest

from tests.test_resolution import build, edges

from butterfly.model import EdgeKind
from butterfly.semdiff import compute_changes


def change_categories(before: dict[str, str], after: dict[str, str]):
    old = build(before)
    new = build(after)
    return compute_changes(old.graph, new.graph)


class ClassificationTests(unittest.TestCase):
    def test_comment_only_edit_is_semantically_empty(self):
        base = {"app.py": "CONST = 1\n\n\ndef run():\n    return CONST\n"}
        updated = {
            "app.py": (
                '"""Module docstring added."""\n\n# a clarifying comment\n'
                "CONST = 1\n\n\ndef run():\n    # inner comment\n    return CONST\n"
            )
        }
        change_set = change_categories(base, updated)
        self.assertEqual(change_set.changes, [])

    def test_body_change_is_detected_but_not_a_signature_change(self):
        base = {"app.py": "def run(x):\n    return x + 1\n"}
        updated = {"app.py": "def run(x):\n    return x + 2\n"}
        change_set = change_categories(base, updated)
        categories = {c.category for c in change_set.changes}
        self.assertEqual(categories, {"body_changed"})

    def test_signature_change_is_detected(self):
        base = {"app.py": "def run(x, y=1):\n    return x + y\n"}
        updated = {"app.py": "def run(x, y=2):\n    return x + y\n"}
        categories = {c.category for c in change_categories(base, updated).changes}
        self.assertIn("signature_changed", categories)

    def test_default_change_counts_as_signature(self):
        base = {"app.py": "def run(x, y=1):\n    return x\n"}
        updated = {"app.py": "def run(x, y=3):\n    return x\n"}
        categories = {c.category for c in change_categories(base, updated).changes}
        self.assertIn("signature_changed", categories)

    def test_return_annotation_change_is_signature(self):
        base = {"app.py": "def run(x) -> int:\n    return x\n"}
        updated = {"app.py": "def run(x) -> str:\n    return x\n"}
        categories = {c.category for c in change_categories(base, updated).changes}
        self.assertIn("signature_changed", categories)

    def test_decorator_change_is_detected(self):
        base = {"app.py": "def deco(fn):\n    return fn\n\n\ndef run():\n    return 1\n"}
        updated = {
            "app.py": "def deco(fn):\n    return fn\n\n\n@deco\ndef run():\n    return 1\n"
        }
        categories = {c.category for c in change_categories(base, updated).changes}
        self.assertIn("decorators_changed", categories)

    def test_removed_function_is_reported_from_old_side(self):
        base = {"app.py": "def gone():\n    return 1\n"}
        updated = {"app.py": "OTHER = 2\n"}
        change_set = change_categories(base, updated)
        removed = [c for c in change_set.changes if c.category == "entity_removed"]
        self.assertEqual([c.qualname for c in removed], ["app.gone"])
        self.assertEqual(removed[0].side, "old")

    def test_constant_value_change(self):
        base = {"app.py": "TIMEOUT = 30\n"}
        updated = {"app.py": "TIMEOUT = 60\n"}
        categories = {c.category for c in change_categories(base, updated).changes}
        self.assertEqual(categories, {"value_changed"})

    def test_base_class_change(self):
        base = {
            "app.py":
                "class A:\n    pass\n\n\nclass B:\n    pass\n\n\nclass C(A):\n    pass\n"
        }
        updated = {
            "app.py":
                "class A:\n    pass\n\n\nclass B:\n    pass\n\n\nclass C(B):\n    pass\n"
        }
        categories = {c.category for c in change_categories(base, updated).changes}
        self.assertIn("bases_changed", categories)

    def test_edge_removal_is_recorded(self):
        base = {
            "app.py": "def helper():\n    return 1\n\n\ndef run():\n    return helper()\n"
        }
        updated = {"app.py": "def helper():\n    return 1\n\n\ndef run():\n    return 2\n"}
        change_set = change_categories(base, updated)
        self.assertIn("edge_removed", {c.category for c in change_set.changes})

    def test_added_function_is_not_treated_as_breaking(self):
        base = {"app.py": "def a():\n    return 1\n"}
        updated = {"app.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n"}
        added = [c for c in change_categories(base, updated).changes
                 if c.category == "entity_added"]
        self.assertTrue(added)
        self.assertFalse(added[0].breaking_hint)

    def test_possible_rename_is_flagged_without_rewriting_identity(self):
        base = {"app.py": "def old_name(x):\n    return x * 2\n"}
        updated = {"app.py": "def new_name(x):\n    return x * 2\n"}
        change_set = change_categories(base, updated)
        removed = [c for c in change_set.changes if c.category == "entity_removed"]
        self.assertEqual(len(removed), 1)
        self.assertIn("may be a rename", removed[0].detail)


class AdversarialSemdiffTests(unittest.TestCase):
    def test_same_module_relocation_and_quote_formatting_are_not_semantic(self):
        base = {
            "app.py": (
                "def alpha(x):\n    return 'hi' + x\n\n\n"
                "def beta(x):\n    return alpha(x)\n"
            ),
        }
        updated = {
            "app.py": (
                '"""Doc."""\n\n'
                "def beta(x):\n    return alpha(x)\n\n"
                "# moved alpha down with double quotes\n"
                'def alpha(x):\n    return "hi" + x\n'
            ),
        }
        cs = change_categories(base, updated)
        self.assertEqual(cs.changes, [])

    def test_cross_module_relocation_emits_removed_and_added_with_hint(self):
        base = {
            "pkg/__init__.py": "",
            "pkg/a.py": "def helper(x):\n    return x + 42\n",
            "pkg/b.py": "def other():\n    return 0\n",
        }
        updated = {
            "pkg/__init__.py": "",
            "pkg/a.py": "",
            "pkg/b.py": "def other():\n    return 0\n\ndef helper(x):\n    return x + 42\n",
        }
        cs = change_categories(base, updated)
        cats = {(c.qualname, c.category): c for c in cs.changes}
        self.assertIn(("pkg.a.helper", "entity_removed"), cats)
        self.assertIn(("pkg.b.helper", "entity_added"), cats)

    def test_decorator_reorder_and_argument_change_and_param_annotation(self):
        base = {
            "app.py": (
                "def d1(f): return f\ndef d2(arg): return lambda f: f\n\n"
                "@d1\n@d2('old')\ndef run(x: int = 1):\n    return x\n"
            ),
        }
        updated = {
            "app.py": (
                "def d1(f): return f\ndef d2(arg): return lambda f: f\n\n"
                "@d2('new')\n@d1\ndef run(x: float = 1):\n    return x\n"
            ),
        }
        cats = {c.category for c in change_categories(base, updated).changes}
        self.assertIn("decorators_changed", cats)
        self.assertIn("signature_changed", cats)

    def test_import_alias_swap_and_duplicate_short_names_do_not_collide(self):
        base = {
            "pkg/__init__.py": "",
            "pkg/a.py": "def save(x):\n    return x\n",
            "pkg/b.py": "def save(x):\n    return x\n",
            "pkg/use.py": "from pkg.a import save as op\ndef go(v):\n    return op(v)\n",
        }
        updated = {
            "pkg/__init__.py": "",
            "pkg/a.py": "def save(x):\n    return x + 1\n",
            "pkg/b.py": "def save(x):\n    return x\n",
            "pkg/use.py": "from pkg.b import save as op\ndef go(v):\n    return op(v)\n",
        }
        cs = change_categories(base, updated)
        changed_qns = {c.qualname for c in cs.changes}
        self.assertIn("pkg.a.save", changed_qns)
        self.assertNotIn("pkg.b.save", changed_qns)
        self.assertIn("pkg.use.go", changed_qns)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
