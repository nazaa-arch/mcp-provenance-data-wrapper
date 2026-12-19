"""Tests for the provenance_mcp CLI."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import unittest

from provenance_mcp.cli import main

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_MANIFEST = str(REPO_ROOT / "examples" / "products_manifest.json")


class TestCLI(unittest.TestCase):
    def test_list_query_inspect_and_verify(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["list", "--manifest", SAMPLE_MANIFEST, "--type", "csv"])
        self.assertEqual(code, 0)
        listed = json.loads(buf.getvalue())
        self.assertEqual(len(listed["products"]), 1)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(
                [
                    "query",
                    "--manifest",
                    SAMPLE_MANIFEST,
                    "--product",
                    "sales_sample_csv",
                    "--limit",
                    "2",
                ]
            )
        self.assertEqual(code, 0)
        queried = json.loads(buf.getvalue())
        self.assertEqual(len(queried["records"]), 2)
        self.assertIn("sha256", queried["provenance"])

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["inspect", "--manifest", SAMPLE_MANIFEST, "--product", "sales_sample_csv"])
        self.assertEqual(code, 0)
        inspected = json.loads(buf.getvalue())
        self.assertEqual(inspected["product_id"], "sales_sample_csv")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["verify", "--manifest", SAMPLE_MANIFEST, "--product", "sales_sample_csv"])
        self.assertEqual(code, 0)
        verified = json.loads(buf.getvalue())
        self.assertTrue(verified["verified"])

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(
                [
                    "verify",
                    "--manifest",
                    SAMPLE_MANIFEST,
                    "--product",
                    "sales_sample_csv",
                    "--sha256",
                    "f" * 64,
                ]
            )
        self.assertEqual(code, 1)
        failed = json.loads(buf.getvalue())
        self.assertFalse(failed["verified"])


if __name__ == "__main__":
    unittest.main()
