"""Contract parsers: SQL, configuration and OpenAPI."""

from __future__ import annotations

import json
import unittest

from tests.support import ROOT  # noqa: F401

from butterfly.contracts import (
    diff_openapi,
    parse_config_keys,
    parse_migration,
    parse_openapi,
    parse_sql,
    is_secret_key,
)

SCHEMA = {
    "orders": {"id", "currency", "total_cents", "status"},
    "payments": {"id", "order_id", "amount"},
}


class SqlTests(unittest.TestCase):
    def test_select_reads_table_and_columns(self):
        statement = parse_sql("SELECT id, currency FROM orders WHERE id = ?", SCHEMA)
        self.assertEqual(statement.kind, "select")
        self.assertEqual(statement.reads, ["orders"])
        self.assertIn("orders.currency", statement.columns)

    def test_insert_writes_and_lists_columns(self):
        statement = parse_sql(
            "INSERT INTO payments (order_id, amount) VALUES (?, ?)", SCHEMA)
        self.assertEqual(statement.kind, "insert")
        self.assertEqual(statement.writes, ["payments"])
        self.assertEqual(statement.columns, ["payments.amount", "payments.order_id"])

    def test_update_detects_write_and_set_columns(self):
        statement = parse_sql(
            "UPDATE inventory SET available = available - ? WHERE sku = ?")
        self.assertEqual(statement.kind, "update")
        self.assertEqual(statement.writes, ["inventory"])
        self.assertIn("inventory.available", statement.columns)

    def test_delete(self):
        statement = parse_sql("DELETE FROM payments WHERE id = ?")
        self.assertEqual(statement.kind, "delete")
        self.assertEqual(statement.writes, ["payments"])

    def test_create_table_columns_and_nullability(self):
        statements = parse_migration(
            "CREATE TABLE things (id INTEGER PRIMARY KEY, name TEXT NOT NULL, note TEXT);")
        self.assertEqual(len(statements), 1)
        columns = {name: nullable for _table, name, nullable in statements[0].create_columns}
        self.assertFalse(columns["name"])
        self.assertTrue(columns["note"])

    def test_alter_table_drop_column(self):
        statement = parse_sql("ALTER TABLE orders DROP COLUMN currency;")
        self.assertEqual(statement.kind, "alter_table")
        self.assertEqual(statement.columns, ["orders.currency"])

    def test_unparseable_statement_returns_none(self):
        self.assertIsNone(parse_sql("PRAGMA foreign_keys = ON"))
        self.assertIsNone(parse_sql("SELECT 1"))

    def test_column_not_inferred_without_schema(self):
        statement = parse_sql("SELECT currency FROM orders")
        self.assertEqual(statement.columns, [])


class ConfigTests(unittest.TestCase):
    def test_json_keys_are_nested_and_never_values(self):
        keys = parse_config_keys(json.dumps({"database": {"url": "secret-value"}}), "config-json")
        self.assertIn("database.url", keys)
        self.assertNotIn("secret-value", keys)

    def test_toml_keys(self):
        keys = parse_config_keys("[service]\nport = 8080\nname = \"api\"\n", "config-toml")
        self.assertIn("service.port", keys)
        self.assertIn("service.name", keys)

    def test_env_keys(self):
        keys = parse_config_keys("PAYMENT_API_KEY=abc\n# comment\nDEBUG=true\n", "env")
        self.assertEqual(keys, ["DEBUG", "PAYMENT_API_KEY"])

    def test_secret_detection(self):
        self.assertTrue(is_secret_key("PAYMENT_API_KEY"))
        self.assertTrue(is_secret_key("db_password"))
        self.assertFalse(is_secret_key("CHECKOUT_CURRENCY"))


def spec(paths: dict) -> dict:
    return {"openapi": "3.0.3", "paths": paths}


def operation(required, response_props, security=None):
    body = {
        "requestBody": {
            "content": {"application/json": {"schema": {
                "type": "object",
                "required": required,
                "properties": {name: {"type": "string"} for name in required},
            }}}
        },
        "responses": {"200": {"content": {"application/json": {"schema": {
            "type": "object",
            "properties": {name: {"type": "string"} for name in response_props},
        }}}}},
    }
    if security is not None:
        body["security"] = security
    return body


class OpenApiTests(unittest.TestCase):
    def test_parse_operations(self):
        operations = parse_openapi(json.dumps(spec({
            "/checkout": {"post": operation(["amount"], ["order_id"])},
        })))
        self.assertIn("POST /checkout", operations)
        operation_model = operations["POST /checkout"]
        self.assertEqual(operation_model.request_required, ["amount"])
        self.assertIn("order_id", operation_model.response_properties["200"])

    def test_breaking_changes(self):
        before = parse_openapi(json.dumps(spec({
            "/checkout": {"post": operation(["amount"], ["order_id", "currency"])},
        })))
        after = parse_openapi(json.dumps(spec({
            "/checkout": {"post": operation(["amount", "region"], ["order_id"])},
        })))
        changes = diff_openapi(before, after)
        kinds = {c.kind for c in changes}
        self.assertIn("required_request_field_added", kinds)
        self.assertIn("response_field_removed", kinds)
        self.assertTrue(all(c.breaking for c in changes))

    def test_endpoint_removed_is_breaking(self):
        before = parse_openapi(json.dumps(spec({
            "/a": {"get": operation([], [])},
        })))
        changes = diff_openapi(before, {})
        self.assertEqual(changes[0].kind, "endpoint_removed")
        self.assertTrue(changes[0].breaking)

    def test_yaml_is_not_guessed(self):
        self.assertEqual(parse_openapi("openapi: 3.0.0\npaths: {}\n"), {})

    def test_invalid_json(self):
        self.assertEqual(parse_openapi("{not json"), {})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
