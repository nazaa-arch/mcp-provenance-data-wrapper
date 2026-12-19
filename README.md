# MCP Provenance-Tagged Data Product Wrapper

[![CI](https://github.com/nazaa-arch/mcp-provenance-data-wrapper/actions/workflows/ci.yml/badge.svg)](https://github.com/nazaa-arch/mcp-provenance-data-wrapper/actions/workflows/ci.yml) ![Update](https://img.shields.io/badge/label-update%20%7C%202026--12--19-2ea44f) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

A lightweight, zero-dependency Python MCP server (plus a TypeScript `@modelcontextprotocol/sdk` template) that wraps **CSV**, **JSON/JSONL**, **read-only SQLite**, and **public HTTP API snapshots** into **provenance-tagged, verifiable data products**.

Every query response carries cryptographic lineage metadata (`sha256`, `citation_uri`, `source_uri`, `extracted_at`, `row_count`, and query parameters) so AI assistants and downstream pipelines can cite, audit, and verify exactly where data came from.

---

## Architecture

```text
  products_manifest.json
           │
           ▼
   ┌───────────────┐
   │  DataCatalog  │  ── Registry, tag/type filtering, hash verification
   └───────┬───────┘
           │
     ┌─────┴──────────────────────────────────┐
     ▼                                        ▼
 Connectors (provenance_mcp/connectors.py)   MCP Server (JSON-RPC 2.0 stdio)
  ├── CSV (csv + UTF-8 BOM handling)          ├── Tools:
  ├── JSON / JSONL                            │    • list_data_products
  ├── SQLite (?mode=ro + SELECT guard         │    • query_data_product
  │           + sqlite3.set_authorizer)       │    • inspect_provenance
  └── Public API Snapshot (urllib + HTTP)     │    • verify_citation_hash
                                              └── Resources:
                                                   • provenance://catalog
                                                   • provenance://product/<id>
```

### Provenance Tagging & Citation URIs

Each extracted `ProvenanceRecord` attaches a `SourceProvenance` object:

- **`sha256`**: Hexadecimal SHA-256 digest of the raw source bytes (for full-source reads) or canonicalized JSON output records (for filtered/SQL-projected subsets).
- **`citation_uri`**: Canonical URN in the form:
  ```text
  urn:provenance:<product_id>:<source_type>:sha256:<digest>
  ```
- **`source_uri`**: Local `file://...` URI or `https://...` endpoint URL.
- **`extracted_at`**: UTC ISO-8601 timestamp (`YYYY-MM-DDTHH:MM:SSZ`).
- **`metadata`**: Source-level audit details (`source_file_sha256`, `total_source_rows`, `byte_size`, `http_status`, `read_only`).

### Read-Only SQLite Guardrails

The SQLite connector enforces defense-in-depth:
1. Opens the database via SQLite URI `file:<path>?mode=ro`.
2. Validates queries with `validate_readonly_sql()` (single statement only; must start with `SELECT` or `WITH`; rejects `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `REPLACE`, `TRUNCATE`, `ATTACH`, `DETACH`, `PRAGMA`, `VACUUM`, `REINDEX`).
3. Registers `conn.set_authorizer(...)` allowing only `SQLITE_SELECT`, `SQLITE_READ`, and `SQLITE_FUNCTION`.

---

## MCP Tools & Resources Specification

### Tools

| Tool | Required Args | Optional Args | Description |
| --- | --- | --- | --- |
| `list_data_products` | — | `tag`, `source_type` | List registered data products in the manifest. |
| `query_data_product` | `product_id` | `query`, `filters`, `limit`, `offset` | Return records bundled with `SourceProvenance`. |
| `inspect_provenance` | `product_id` | `query` | Return only `SourceProvenance` metadata and citation URI. |
| `verify_citation_hash` | `product_id` | `expected_sha256`, `expected_citation_uri`, `query` | Verify live data against an expected digest or manifest baseline. |

### Resources

- `provenance://catalog` — JSON summary of all registered data products.
- `provenance://product/<id>` — Provenance-tagged preview (up to 50 rows) for a specific product.

---

## Installation

### Python Core (Zero External Runtime Dependencies)

Requires **Python 3.10+**. No `pip` packages are needed to run the server or tests.

```bash
# Editable install (optional, exposes `provenance-mcp` command)
pip install -e .

# Or run directly as a module
python -m provenance_mcp --help
```

### Run Unit Tests

```bash
python -m unittest discover -s tests -v
```

---

## CLI & Stdio MCP Usage

### CLI Examples

```bash
# List products from the sample manifest
python -m provenance_mcp list --manifest examples/products_manifest.json

# Query the sample CSV product
python -m provenance_mcp query --manifest examples/products_manifest.json --product sales_sample_csv --limit 3

# Inspect SHA-256 and citation URI
python -m provenance_mcp inspect --manifest examples/products_manifest.json --product sales_sample_csv

# Verify against manifest expected_sha256
python -m provenance_mcp verify --manifest examples/products_manifest.json --product sales_sample_csv
```

### Start the Stdio MCP Server

```bash
python -m provenance_mcp serve --manifest examples/products_manifest.json
```

Example MCP client configuration (`claude_desktop_config.json` or any MCP host):

```json
{
  "mcpServers": {
    "provenance-data": {
      "command": "python",
      "args": [
        "-m",
        "provenance_mcp",
        "serve",
        "--manifest",
        "examples/products_manifest.json"
      ]
    }
  }
}
```

Example JSON-RPC 2.0 request over stdin:

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"verify_citation_hash","arguments":{"product_id":"sales_sample_csv"}}}
```

---

## TypeScript MCP Server Template (`ts/`)

A matching TypeScript MCP server template built on `@modelcontextprotocol/sdk` and `zod` is provided in [`ts/`](ts/):

- `ts/package.json` — Scripts (`build`, `start`, `typecheck`) and `@modelcontextprotocol/sdk` dependencies.
- `ts/tsconfig.json` — Strict ES2022 / NodeNext configuration.
- `ts/src/provenance.ts` — `TsProvenanceCatalog`, SHA-256 hashing, `urn:provenance:...` citation builder, CSV/JSON/API loaders, and `validateReadonlySql`.
- `ts/src/index.ts` — `McpServer` + `StdioServerTransport` exposing `list_data_products`, `query_data_product`, `inspect_provenance`, `verify_citation_hash`, and `provenance://catalog`.

```bash
cd ts
npm install
npm run build
PROVENANCE_MANIFEST=../examples/products_manifest.json npm start
```

---

## License

MIT License — Copyright (c) 2026 Muhammad Naza Firmansyah. See [LICENSE](LICENSE).
