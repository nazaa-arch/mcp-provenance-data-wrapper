"""Tests for the JSON-RPC 2.0 stdio MCP server."""

from __future__ import annotations

import io
import json
from pathlib import Path
import unittest

from provenance_mcp.catalog import DataCatalog
from provenance_mcp.mcp_server import ProvenanceMCPServer

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_MANIFEST = REPO_ROOT / "examples" / "products_manifest.json"


class TestMCPServer(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = DataCatalog.from_manifest(SAMPLE_MANIFEST)
        self.server = ProvenanceMCPServer(self.catalog)

    def test_initialize_and_tools_list(self) -> None:
        init_resp = self.server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        )
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "mcp-provenance-data-wrapper")

        # Notifications return None
        notif_resp = self.server.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        )
        self.assertIsNone(notif_resp)

        tools_resp = self.server.handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        )
        assert tools_resp is not None
        tool_names = {tool["name"] for tool in tools_resp["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {
                "list_data_products",
                "query_data_product",
                "inspect_provenance",
                "verify_citation_hash",
            },
        )

    def test_tool_calls_and_error_handling(self) -> None:
        query_resp = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "query_data_product",
                    "arguments": {"product_id": "sales_sample_csv", "limit": 2},
                },
            }
        )
        assert query_resp is not None
        self.assertFalse(query_resp["result"]["isError"])
        payload = json.loads(query_resp["result"]["content"][0]["text"])
        self.assertEqual(len(payload["records"]), 2)
        self.assertTrue(payload["provenance"]["citation_uri"].startswith("urn:provenance:sales_sample_csv:"))

        inspect_resp = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "inspect_provenance",
                    "arguments": {"product_id": "sales_sample_csv"},
                },
            }
        )
        assert inspect_resp is not None
        prov = json.loads(inspect_resp["result"]["content"][0]["text"])
        self.assertEqual(prov["row_count"], 8)

        verify_resp = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "verify_citation_hash",
                    "arguments": {"product_id": "sales_sample_csv"},
                },
            }
        )
        assert verify_resp is not None
        verify_payload = json.loads(verify_resp["result"]["content"][0]["text"])
        self.assertTrue(verify_payload["verified"])

        missing_resp = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "query_data_product",
                    "arguments": {"product_id": "unknown_id"},
                },
            }
        )
        assert missing_resp is not None
        self.assertTrue(missing_resp["result"]["isError"])

    def test_resources_and_stdio_roundtrip(self) -> None:
        res_list = self.server.handle_message(
            {"jsonrpc": "2.0", "id": 7, "method": "resources/list", "params": {}}
        )
        assert res_list is not None
        uris = {r["uri"] for r in res_list["result"]["resources"]}
        self.assertIn("provenance://catalog", uris)
        self.assertIn("provenance://product/sales_sample_csv", uris)

        res_read = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "resources/read",
                "params": {"uri": "provenance://product/sales_sample_csv"},
            }
        )
        assert res_read is not None
        data = json.loads(res_read["result"]["contents"][0]["text"])
        self.assertEqual(data["product"]["id"], "sales_sample_csv")

        # Line-delimited stdio roundtrip
        stdin = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping", "params": {}}) + "\n"
        )
        stdout = io.StringIO()
        self.server.serve_stdio(stdin=stdin, stdout=stdout)
        reply = json.loads(stdout.getvalue().strip())
        self.assertEqual(reply["id"], 9)
        self.assertEqual(reply["result"], {})

        # Content-Length framed stdio roundtrip
        req_body = json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping", "params": {}})
        framed_in = io.StringIO(f"Content-Length: {len(req_body)}\r\n\r\n{req_body}")
        framed_out = io.StringIO()
        self.server.serve_stdio(stdin=framed_in, stdout=framed_out)
        raw_out = framed_out.getvalue()
        self.assertTrue(raw_out.startswith("Content-Length:"))
        _, body = raw_out.split("\r\n\r\n", 1)
        self.assertEqual(json.loads(body)["id"], 10)


if __name__ == "__main__":
    unittest.main()
