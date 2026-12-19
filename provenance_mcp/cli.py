"""Command-line interface for the MCP Provenance-Tagged Data Product Wrapper."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .catalog import DataCatalog, ProductNotFoundError
from .connectors import ConnectorError
from .mcp_server import ProvenanceMCPServer

DEFAULT_MANIFEST = Path("examples/products_manifest.json")


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the provenance-mcp CLI."""
    parser = argparse.ArgumentParser(
        prog="provenance-mcp",
        description="Wrap CSV, JSON, SQLite, and public API snapshots as provenance-tagged MCP data products.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_cmd = subparsers.add_parser("serve", help="Start the JSON-RPC 2.0 stdio MCP server.")
    serve_cmd.add_argument(
        "--manifest",
        default=str(DEFAULT_MANIFEST),
        help="Path to the data products manifest JSON file.",
    )

    list_cmd = subparsers.add_parser("list", help="List registered data products.")
    list_cmd.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Manifest JSON path.")
    list_cmd.add_argument("--tag", default=None, help="Filter products by tag.")
    list_cmd.add_argument("--type", dest="source_type", default=None, help="Filter by source_type.")

    query_cmd = subparsers.add_parser("query", help="Query a data product with provenance metadata.")
    query_cmd.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Manifest JSON path.")
    query_cmd.add_argument("--product", required=True, help="Data product ID to query.")
    query_cmd.add_argument("--query", default=None, help="Read-only SQL query (for sqlite).")
    query_cmd.add_argument("--limit", type=int, default=None, help="Maximum number of rows.")
    query_cmd.add_argument("--offset", type=int, default=0, help="Row offset.")

    inspect_cmd = subparsers.add_parser("inspect", help="Inspect SHA-256 hash and citation URI.")
    inspect_cmd.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Manifest JSON path.")
    inspect_cmd.add_argument("--product", required=True, help="Data product ID to inspect.")
    inspect_cmd.add_argument("--query", default=None, help="Read-only SQL query (for sqlite).")

    verify_cmd = subparsers.add_parser("verify", help="Verify a data product against an expected hash or citation URI.")
    verify_cmd.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Manifest JSON path.")
    verify_cmd.add_argument("--product", required=True, help="Data product ID to verify.")
    verify_cmd.add_argument("--sha256", default=None, help="Expected SHA-256 hex digest.")
    verify_cmd.add_argument("--citation", default=None, help="Expected citation URI.")
    verify_cmd.add_argument("--query", default=None, help="Read-only SQL query (for sqlite).")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit status."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        catalog = DataCatalog.from_manifest(args.manifest)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    if args.command == "serve":
        server = ProvenanceMCPServer(catalog)
        server.serve_stdio()
        return 0

    try:
        if args.command == "list":
            products = catalog.list_products(tag=args.tag, source_type=args.source_type)
            print(json.dumps({"products": [p.to_dict() for p in products]}, indent=2))
            return 0

        if args.command == "query":
            record = catalog.query_product(
                product_id=args.product,
                query=args.query,
                limit=args.limit,
                offset=args.offset,
            )
            print(json.dumps(record.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "inspect":
            provenance = catalog.inspect_provenance(product_id=args.product, query=args.query)
            print(json.dumps(provenance.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "verify":
            report = catalog.verify_citation(
                product_id=args.product,
                expected_sha256=args.sha256,
                expected_citation_uri=args.citation,
                query=args.query,
            )
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0 if report["verified"] else 1
    except (ProductNotFoundError, ConnectorError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1

    return 0
