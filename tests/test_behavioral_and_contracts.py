"""Tests for behavioral change classifiers, failure-mode propagation, and expanded contracts."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from butterfly import engine
from butterfly.behavior import classify_python_behavior, classify_text_slice_behavior
from butterfly.contracts import diff_openapi, parse_migration, parse_openapi, parse_sql, track_migration_sequence
from tests.support import commit_all, run_git


def _git_repo(files: dict[str, str], tmp: Path) -> Path:
    repo = tmp / "behrepo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    run_git(repo, "init", "-q")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "base")
    return repo


class BehavioralSemanticsTests(unittest.TestCase):
    def test_boundary_exception_return_and_auth_signals_propagate_to_findings(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _git_repo(
                {
                    "app/billing.py": (
                        "def approve_charge(amount: float, token_role: str = 'user') -> bool:\n"
                        "    if token_role != 'admin':\n"
                        "        raise PermissionError('forbidden')\n"
                        "    if amount > 100:\n"
                        "        return False\n"
                        "    return True\n\n"
                        "def checkout(total: float) -> bool:\n"
                        "    return approve_charge(total)\n"
                    ),
                },
                Path(td),
            )
            (repo / "app" / "billing.py").write_text(
                "def approve_charge(amount: float, token_role: str = 'guest') -> bool:\n"
                "    if amount >= 100:\n"
                "        return None\n"
                "    return True\n\n"
                "def checkout(total: float) -> bool:\n"
                "    return approve_charge(total)\n",
                encoding="utf-8",
            )
            commit_all(repo, "Alter boundary, default, exception, auth guard, and return")

            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            chg = next(c for c in analysis.change_set.changes if c.qualname == "app.billing.approve_charge")
            self.assertIn("boundary_condition_changed", chg.behavioral_signals)
            self.assertIn("return_contract_changed", chg.behavioral_signals)
            self.assertIn("exception_behavior_changed", chg.behavioral_signals)
            self.assertIn("default_argument_changed", chg.behavioral_signals)
            self.assertIn("auth_check_changed", chg.behavioral_signals)
            self.assertTrue(any("100" in s for s in chg.boundary_suggestions))

            f_dict = analysis.document["impact"]["findings"][0]
            self.assertEqual(f_dict["failure_mode"], "incompatible_invocation")

    def test_pure_boundary_body_change_maps_to_changed_boundary_behavior(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _git_repo(
                {
                    "app/limits.py": (
                        "def within_quota(n: int) -> bool:\n"
                        "    return n < 10\n\n"
                        "def check_user(n: int) -> bool:\n"
                        "    return within_quota(n)\n"
                    ),
                },
                Path(td),
            )
            (repo / "app" / "limits.py").write_text(
                "def within_quota(n: int) -> bool:\n"
                "    return n <= 10\n\n"
                "def check_user(n: int) -> bool:\n"
                "    return within_quota(n)\n",
                encoding="utf-8",
            )
            commit_all(repo, "Flip < to <=")
            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            f_dict = analysis.document["impact"]["findings"][0]
            self.assertEqual(f_dict["failure_mode"], "changed_boundary_behavior")
            self.assertIn("runtime breakage is not proven", f_dict["failure_note"].lower())

    def test_auth_check_body_change_maps_to_changed_authorization_behavior(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _git_repo(
                {
                    "app/auth.py": (
                        "def require_token(token: str) -> bool:\n"
                        "    return len(token) >= 12\n\n"
                        "def handle_request(token: str) -> bool:\n"
                        "    return require_token(token)\n"
                    ),
                },
                Path(td),
            )
            (repo / "app" / "auth.py").write_text(
                "def require_token(token: str) -> bool:\n"
                "    return len(token) >= 24\n\n"
                "def handle_request(token: str) -> bool:\n"
                "    return require_token(token)\n",
                encoding="utf-8",
            )
            commit_all(repo, "Strengthen token length guard")
            analysis = engine.analyze_repository(
                str(repo), mode="base-head", base="HEAD~1", head="HEAD", use_cache=False
            )
            f_dict = analysis.document["impact"]["findings"][0]
            self.assertEqual(f_dict["failure_mode"], "changed_authorization_behavior")


class ExpandedContractTests(unittest.TestCase):
    def test_cyclic_openapi_ref_does_not_recurse_and_catches_enum_null_param_status(self):
        old_spec = json.dumps({
            "openapi": "3.0.3",
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "properties": {
                            "next": {"$ref": "#/components/schemas/Node"},
                            "status": {"type": "string", "enum": ["PENDING", "PAID"], "nullable": False},
                        },
                    },
                    "CreateReq": {
                        "type": "object",
                        "properties": {
                            "tier": {"type": "string", "enum": ["free", "pro"]},
                            "note": {"type": "string", "nullable": True},
                        },
                    },
                }
            },
            "paths": {
                "/orders": {
                    "post": {
                        "parameters": [{"name": "region", "in": "query", "required": False, "schema": {"type": "string"}}],
                        "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/CreateReq"}}}},
                        "responses": {
                            "200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}},
                            "202": {"description": "Accepted"},
                        },
                    }
                }
            },
        })
        new_spec = json.dumps({
            "openapi": "3.0.3",
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "properties": {
                            "next": {"$ref": "#/components/schemas/Node"},
                            "status": {"type": "string", "enum": ["PAID"], "nullable": True},
                        },
                    },
                    "CreateReq": {
                        "type": "object",
                        "properties": {
                            "tier": {"type": "string", "enum": ["pro"]},
                            "note": {"type": "string", "nullable": False},
                        },
                    },
                }
            },
            "paths": {
                "/orders": {
                    "post": {
                        "parameters": [{"name": "region", "in": "query", "required": True, "schema": {"type": "integer"}}],
                        "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/CreateReq"}}}},
                        "responses": {
                            "200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}},
                        },
                    }
                }
            },
        })
        old_ops = parse_openapi(old_spec)
        self.assertEqual(old_ops["POST /orders"].response_properties.get("200", {}).get("next"), "Node")
        new_ops = parse_openapi(new_spec)
        changes = diff_openapi(old_ops, new_ops)
        kinds = {c.kind for c in changes}
        self.assertIn("response_status_removed", kinds)
        self.assertIn("enum_value_removed", kinds)
        self.assertIn("nullability_changed", kinds)
        self.assertIn("parameter_breaking_change", kinds)

    def test_sql_rename_alter_and_migration_sequence_honesty(self):
        stmts1 = parse_migration("CREATE TABLE orders (id INT NOT NULL, total DECIMAL);")
        stmts2 = parse_migration(
            "ALTER TABLE orders RENAME COLUMN total TO amount_cents;\n"
            "ALTER TABLE orders ADD COLUMN tenant_id INT NOT NULL;\n"
            "ALTER TABLE orders ALTER COLUMN id SET NOT NULL;"
        )
        self.assertEqual(stmts2[0].kind, "rename_column")
        self.assertEqual(stmts2[1].kind, "alter_table")
        self.assertEqual(stmts2[2].kind, "alter_column")
        seq = track_migration_sequence([("0001.sql", stmts1), ("0002.sql", stmts2)])
        trans_kinds = {t["kind"] for t in seq["breaking_transitions"]}
        self.assertIn("column_renamed", trans_kinds)
        self.assertIn("non_nullable_column_added", trans_kinds)
        self.assertIn("live database state is unknown", seq["live_db_note"].lower())

    def test_hostile_deep_python_and_ts_text_slice_classifier(self):
        deep = "(" * 300 + "1" + ")" * 300
        res_deep = classify_python_behavior(deep, "def f(): return 1", qualname="f", old_line=1, new_line=1)
        self.assertEqual(res_deep.signals, [])

        old_ts = (
            "export async function submit(x: number) {\n"
            "  if (!isAdmin(x)) { throw new Error('deny'); }\n"
            "  if (x < 10) { return false; }\n"
            "  return fetch('/api');\n"
            "}\n"
        )
        new_ts = (
            "export async function submit(x: number) {\n"
            "  if (!isSuperAdmin(x)) { throw new Error('forbidden'); }\n"
            "  if (x <= 10) { return null; }\n"
            "  return axios('/api');\n"
            "}\n"
        )
        ts_diff = classify_text_slice_behavior(
            old_ts, new_ts, old_start=1, old_end=5, new_start=1, new_end=5
        )
        self.assertIn("boundary_condition_changed", ts_diff.signals)
        self.assertIn("auth_check_changed", ts_diff.signals)
        self.assertIn("return_contract_changed", ts_diff.signals)
        self.assertIn("side_effect_changed", ts_diff.signals)
        self.assertIn("exception_behavior_changed", ts_diff.signals)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
