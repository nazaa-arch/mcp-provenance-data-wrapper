"""MCP Provenance-Tagged Data Product Wrapper."""

from __future__ import annotations

__version__ = "0.1.0"

from .catalog import DataCatalog, ProductNotFoundError
from .connectors import (
    ConnectorError,
    UnsafeQueryError,
    build_citation_uri,
    compute_sha256_bytes,
    compute_sha256_records,
    load_product_data,
    validate_readonly_sql,
)
from .mcp_server import ProvenanceMCPServer
from .models import DataProduct, ProvenanceRecord, SourceProvenance

__all__ = [
    "__version__",
    "ConnectorError",
    "DataCatalog",
    "DataProduct",
    "ProductNotFoundError",
    "ProvenanceMCPServer",
    "ProvenanceRecord",
    "SourceProvenance",
    "UnsafeQueryError",
    "build_citation_uri",
    "compute_sha256_bytes",
    "compute_sha256_records",
    "load_product_data",
    "validate_readonly_sql",
]
