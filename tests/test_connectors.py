"""Tests for CSV, JSON/JSONL, read-only SQLite, and API snapshot connectors."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from provenance_mcp.connectors import (
    ConnectorError,
    UnsafeQueryError,
    build_citation_uri,
    compute_sha256_bytes,
    load_product_data,
    validate_readonly_sql,
)
from provenance_mcp.models import DataProduct


class _FakeHttpResponse:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/json") -> None:
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


class TestConnectors(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_csv_connector_tags_sha256_and_citation_uri(self) -> None:
        csv_path = self.root / "metrics.csv"
        csv_bytes = b"id,region,amount\n1,APAC,100\n2,EMEA,200\n3,APAC,300\n"
        csv_path.write_bytes(csv_bytes)
        expected_hash = compute_sha256_bytes(csv_bytes)

        product = DataProduct(
            id="metrics_csv",
            name="Metrics",
            description="Sample",
            source_type="csv",
            location="metrics.csv",
        )
        full = load_product_data(product, base_dir=self.root)
        self.assertEqual(full.provenance.sha256, expected_hash)
        self.assertEqual(
            full.provenance.citation_uri,
            build_citation_uri("metrics_csv", expected_hash, "csv"),
        )
        self.assertEqual(full.provenance.row_count, 3)
        self.assertEqual(full.columns, ("id", "region", "amount"))

        filtered = load_product_data(
            product,
            base_dir=self.root,
            filters={"region": "apac"},
            limit=1,
            offset=1,
        )
        self.assertEqual(filtered.provenance.row_count, 1)
        self.assertEqual(filtered.records[0]["id"], "3")
        self.assertNotEqual(filtered.provenance.sha256, expected_hash)
        self.assertEqual(filtered.provenance.metadata["source_file_sha256"], expected_hash)

    def test_json_and_jsonl_connectors(self) -> None:
        json_path = self.root / "items.json"
        json_path.write_text(
            json.dumps({"records": [{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}]}),
            encoding="utf-8",
        )
        json_product = DataProduct(
            id="items_json",
            name="Items JSON",
            description="JSON list",
            source_type="json",
            location=str(json_path),
        )
        res_json = load_product_data(json_product)
        self.assertEqual(res_json.provenance.row_count, 2)
        self.assertEqual(res_json.records[1]["name"], "beta")

        jsonl_path = self.root / "events.jsonl"
        jsonl_path.write_text('{"event":"boot"}\n{"event":"ready"}\n', encoding="utf-8")
        jsonl_product = DataProduct(
            id="events_jsonl",
            name="Events JSONL",
            description="JSONL stream",
            source_type="jsonl",
            location="events.jsonl",
        )
        res_jsonl = load_product_data(jsonl_product, base_dir=self.root)
        self.assertEqual(res_jsonl.provenance.source_type, "jsonl")
        self.assertEqual(res_jsonl.provenance.row_count, 2)

    def test_sqlite_readonly_select_and_guardrails(self) -> None:
        db_path = self.root / "warehouse.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, region TEXT, total REAL)")
        conn.execute("INSERT INTO orders (region, total) VALUES ('APAC', 150.0), ('EMEA', 250.0)")
        conn.commit()
        conn.close()

        product = DataProduct(
            id="orders_sqlite",
            name="Orders DB",
            description="SQLite orders",
            source_type="sqlite",
            location="warehouse.db",
            default_query="SELECT id, region, total FROM orders ORDER BY id",
        )
        res = load_product_data(product, base_dir=self.root)
        self.assertEqual(res.provenance.row_count, 2)
        self.assertTrue(res.provenance.metadata["read_only"])
        self.assertEqual(res.records[0]["region"], "APAC")

        cte_res = load_product_data(
            product,
            base_dir=self.root,
            query="WITH apac AS (SELECT * FROM orders WHERE region = 'APAC') SELECT * FROM apac;",
        )
        self.assertEqual(cte_res.provenance.row_count, 1)

        unsafe_queries = [
            "",
            "INSERT INTO orders (region, total) VALUES ('US', 99)",
            "UPDATE orders SET total = 0",
            "DELETE FROM orders",
            "DROP TABLE orders",
            "PRAGMA table_info(orders)",
            "SELECT * FROM orders; DROP TABLE orders",
            "ATTACH DATABASE ':memory:' AS extra",
        ]
        for bad_sql in unsafe_queries:
            with self.subTest(bad_sql=bad_sql):
                with self.assertRaises(UnsafeQueryError):
                    validate_readonly_sql(bad_sql)
                with self.assertRaises(UnsafeQueryError):
                    load_product_data(product, base_dir=self.root, query=bad_sql)

    def test_api_snapshot_connector_with_mock_opener(self) -> None:
        payload = json.dumps([{"id": 10, "status": "ok"}, {"id": 11, "status": "warn"}]).encode("utf-8")
        expected_hash = compute_sha256_bytes(payload)

        def fake_opener(request: object, timeout: float = 15.0) -> _FakeHttpResponse:
            return _FakeHttpResponse(payload, status=200)

        product = DataProduct(
            id="status_api",
            name="Status API",
            description="Mock API snapshot",
            source_type="api",
            location="https://api.example.org/v1/status",
        )
        res = load_product_data(product, opener=fake_opener)
        self.assertEqual(res.provenance.sha256, expected_hash)
        self.assertEqual(res.provenance.metadata["http_status"], 200)
        self.assertEqual(res.provenance.row_count, 2)

        bad_product = DataProduct(
            id="bad_api",
            name="Bad API",
            description="Non-HTTP scheme",
            source_type="api",
            location="ftp://example.org/data.json",
        )
        with self.assertRaises(ConnectorError):
            load_product_data(bad_product, opener=fake_opener)


if __name__ == "__main__":
    unittest.main()
