"""Tests for DataCatalog manifest loading, querying, and citation verification."""

from __future__ import annotations

from pathlib import Path
import unittest

from provenance_mcp.catalog import DataCatalog, ProductNotFoundError
from provenance_mcp.connectors import build_citation_uri

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_MANIFEST = REPO_ROOT / "examples" / "products_manifest.json"


class TestCatalog(unittest.TestCase):
    def test_load_sample_manifest_and_filter(self) -> None:
        catalog = DataCatalog.from_manifest(SAMPLE_MANIFEST)
        all_products = catalog.list_products()
        self.assertGreaterEqual(len(all_products), 2)

        csv_products = catalog.list_products(source_type="csv")
        self.assertEqual([p.id for p in csv_products], ["sales_sample_csv"])

        tagged = catalog.list_products(tag="SAMPLE")
        self.assertEqual([p.id for p in tagged], ["sales_sample_csv"])

        with self.assertRaises(ProductNotFoundError):
            catalog.get_product("does_not_exist")

    def test_verify_citation_baseline_and_mismatch(self) -> None:
        catalog = DataCatalog.from_manifest(SAMPLE_MANIFEST)
        report = catalog.verify_citation("sales_sample_csv")
        self.assertTrue(report["verified"])
        self.assertTrue(report["has_baseline"])
        self.assertTrue(report["hash_matches"])

        expected_uri = build_citation_uri("sales_sample_csv", report["actual_sha256"], "csv")
        uri_report = catalog.verify_citation(
            "sales_sample_csv",
            expected_citation_uri=expected_uri,
        )
        self.assertTrue(uri_report["verified"])
        self.assertTrue(uri_report["citation_uri_matches"])

        bad_report = catalog.verify_citation(
            "sales_sample_csv",
            expected_sha256="0" * 64,
        )
        self.assertFalse(bad_report["verified"])
        self.assertFalse(bad_report["hash_matches"])


if __name__ == "__main__":
    unittest.main()
