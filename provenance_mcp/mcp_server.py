"""Zero-dependency JSON-RPC 2.0 stdio MCP server for provenance-tagged data products."""

from __future__ import annotations

import json
import sys
from typing import Any, Callable, TextIO

from . import __version__
from .catalog import DataCatalog, ProductNotFoundError
from .connectors import ConnectorError

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "mcp-provenance-data-wrapper"

TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "list_data_products",
        "description": "List all registered provenance-tracked data products in the catalog.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag": {
                    "type": "string",
                    "description": "Optional tag filter (case-insensitive).",
                },
                "source_type": {
                    "type": "string",
                    "enum": ["csv", "json", "jsonl", "sqlite", "api"],
                    "description": "Optional source connector type filter.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "query_data_product",
        "description": (
            "Query a registered data product and return records bundled with "
            "SHA-256 source hash, citation URI, and extraction timestamp."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "Unique identifier of the registered data product.",
                },
                "query": {
                    "type": "string",
                    "description": "Optional read-only SQL SELECT query (for sqlite products).",
                },
                "filters": {
                    "type": "object",
                    "description": "Optional exact key-value row filters.",
                    "additionalProperties": True,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Maximum number of rows to return.",
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Number of rows to skip before returning results.",
                },
            },
            "required": ["product_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_provenance",
        "description": (
            "Inspect source URI, SHA-256 hash, canonical citation URI, and extraction "
            "metadata for a data product without returning full row payloads."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "Unique identifier of the registered data product.",
                },
                "query": {
                    "type": "string",
                    "description": "Optional read-only SQL SELECT query (for sqlite products).",
                },
            },
            "required": ["product_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_citation_hash",
        "description": (
            "Verify a data product's live payload against an expected SHA-256 digest "
            "and/or citation URI (or its manifest baseline hash)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "Unique identifier of the registered data product.",
                },
                "expected_sha256": {
                    "type": "string",
                    "description": "Expected lowercase/uppercase hex SHA-256 digest.",
                },
                "expected_citation_uri": {
                    "type": "string",
                    "description": "Expected canonical provenance citation URI.",
                },
                "query": {
                    "type": "string",
                    "description": "Optional read-only SQL SELECT query (for sqlite products).",
                },
            },
            "required": ["product_id"],
            "additionalProperties": False,
        },
    },
)


class ProvenanceMCPServer:
    """JSON-RPC 2.0 MCP server exposing provenance-tagged data tools and resources."""

    def __init__(
        self,
        catalog: DataCatalog,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.catalog = catalog
        self.opener = opener

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single parsed JSON-RPC 2.0 request or notification."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error_response(None, -32600, "Invalid Request: expected JSON-RPC 2.0 object.")

        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        if not isinstance(method, str) or not method:
            return _error_response(req_id, -32600, "Invalid Request: missing method.")
        if not isinstance(params, dict):
            return _error_response(req_id, -32602, "Invalid params: expected JSON object.")

        # Notifications carry no id and expect no JSON-RPC response.
        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            result = self._dispatch(method, params)
        except ProductNotFoundError as exc:
            return _error_response(req_id, -32602, str(exc))
        except (ConnectorError, ValueError) as exc:
            return _error_response(req_id, -32602, str(exc))
        except KeyError as exc:
            return _error_response(req_id, -32602, f"Missing required parameter: {exc}")
        except NotImplementedError as exc:
            return _error_response(req_id, -32601, str(exc))
        except Exception as exc:  # pragma: no cover - defensive boundary
            return _error_response(req_id, -32603, f"Internal error: {exc}")

        if req_id is None:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            return {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": __version__,
                },
            }

        if method == "ping":
            return {}

        if method == "tools/list":
            return {"tools": list(TOOL_DEFINITIONS)}

        if method == "tools/call":
            return self._handle_tool_call(params)

        if method == "resources/list":
            return self._handle_resources_list()

        if method == "resources/read":
            return self._handle_resources_read(params)

        raise NotImplementedError(f"Method not found: {method}")

    def _handle_tool_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ValueError("tools/call requires string 'name' and object 'arguments'.")

        try:
            payload = self._execute_tool(name, arguments)
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, indent=2, ensure_ascii=False),
                    }
                ],
                "isError": False,
            }
        except (ProductNotFoundError, ConnectorError, ValueError, KeyError) as exc:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"error": str(exc)}, indent=2, ensure_ascii=False),
                    }
                ],
                "isError": True,
            }

    def _execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "list_data_products":
            products = self.catalog.list_products(
                tag=arguments.get("tag"),
                source_type=arguments.get("source_type"),
            )
            return {
                "count": len(products),
                "products": [product.to_dict() for product in products],
            }

        if name == "query_data_product":
            product_id = _require_str(arguments, "product_id")
            record = self.catalog.query_product(
                product_id=product_id,
                query=arguments.get("query"),
                filters=arguments.get("filters"),
                limit=arguments.get("limit"),
                offset=int(arguments.get("offset", 0)),
                opener=self.opener,
            )
            return record.to_dict()

        if name == "inspect_provenance":
            product_id = _require_str(arguments, "product_id")
            provenance = self.catalog.inspect_provenance(
                product_id=product_id,
                query=arguments.get("query"),
                opener=self.opener,
            )
            return provenance.to_dict()

        if name == "verify_citation_hash":
            product_id = _require_str(arguments, "product_id")
            return self.catalog.verify_citation(
                product_id=product_id,
                expected_sha256=arguments.get("expected_sha256"),
                expected_citation_uri=arguments.get("expected_citation_uri"),
                query=arguments.get("query"),
                opener=self.opener,
            )

        raise ValueError(f"Unknown tool: {name}")

    def _handle_resources_list(self) -> dict[str, Any]:
        resources: list[dict[str, Any]] = [
            {
                "uri": "provenance://catalog",
                "name": "Data Product Catalog",
                "description": "Manifest summary of all registered provenance-tagged data products.",
                "mimeType": "application/json",
            }
        ]
        for product in self.catalog.list_products():
            resources.append(
                {
                    "uri": f"provenance://product/{product.id}",
                    "name": product.name,
                    "description": product.description or f"{product.source_type} data product",
                    "mimeType": "application/json",
                }
            )
        return {"resources": resources}

    def _handle_resources_read(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise ValueError("resources/read requires a non-empty string 'uri'.")

        if uri == "provenance://catalog":
            catalog_doc = {
                "products": [product.to_dict() for product in self.catalog.list_products()]
            }
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(catalog_doc, indent=2, ensure_ascii=False),
                    }
                ]
            }

        prefix = "provenance://product/"
        if uri.startswith(prefix):
            product_id = uri[len(prefix) :]
            record = self.catalog.query_product(
                product_id=product_id,
                limit=50,
                opener=self.opener,
            )
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(record.to_dict(), indent=2, ensure_ascii=False),
                    }
                ]
            }

        raise ValueError(f"Unknown resource URI: {uri}")

    def serve_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        """Run the JSON-RPC 2.0 loop over stdio until EOF."""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout

        while True:
            raw_line = in_stream.readline()
            if raw_line == "":
                break
            stripped = raw_line.strip()
            if not stripped:
                continue

            use_content_length = False
            if stripped.lower().startswith("content-length:"):
                use_content_length = True
                length = int(stripped.split(":", 1)[1].strip())
                # Consume remaining header lines up to blank separator line.
                while True:
                    header_line = in_stream.readline()
                    if header_line in ("", "\n", "\r\n"):
                        break
                payload_text = in_stream.read(length)
            else:
                payload_text = stripped

            try:
                message = json.loads(payload_text)
            except json.JSONDecodeError as exc:
                response = _error_response(None, -32700, f"Parse error: {exc}")
            else:
                response = self.handle_message(message)

            if response is not None:
                serialized = json.dumps(response, ensure_ascii=False)
                if use_content_length:
                    encoded_len = len(serialized.encode("utf-8"))
                    out_stream.write(f"Content-Length: {encoded_len}\r\n\r\n{serialized}")
                else:
                    out_stream.write(serialized + "\n")
                out_stream.flush()


def _require_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Parameter '{key}' must be a non-empty string.")
    return value.strip()


def _error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": code,
            "message": message,
        },
    }
