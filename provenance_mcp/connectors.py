"""Connectors for CSV, JSON/JSONL, read-only SQLite, and public API snapshots."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable, Sequence
from urllib.parse import urlparse
from urllib.request import Request, url2pathname, urlopen

from .models import DataProduct, ProvenanceRecord, SourceProvenance

_FORBIDDEN_SQL_KEYWORDS = frozenset(
    {
        "ALTER",
        "ATTACH",
        "CREATE",
        "DELETE",
        "DETACH",
        "DROP",
        "INSERT",
        "PRAGMA",
        "REINDEX",
        "REPLACE",
        "TRUNCATE",
        "UPDATE",
        "VACUUM",
    }
)

_SQL_KEYWORD_RE = re.compile(r"\b([A-Za-z_]+)\b")
_SQL_LINE_COMMENT_RE = re.compile(r"--[^\r\n]*")
_SQL_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


class ConnectorError(Exception):
    """Raised when a connector fails to read or validate a data source."""


class UnsafeQueryError(ConnectorError):
    """Raised when a SQLite query violates read-only SELECT rules."""


def utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as ISO-8601."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compute_sha256_bytes(payload: bytes) -> str:
    """Compute a lowercase hexadecimal SHA-256 digest for raw bytes."""
    return hashlib.sha256(payload).hexdigest()


def compute_sha256_records(records: Sequence[dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 digest over canonicalized JSON records."""
    canonical = json.dumps(
        list(records),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return compute_sha256_bytes(canonical)


def build_citation_uri(product_id: str, sha256_digest: str, source_type: str) -> str:
    """Build a canonical URN citation URI for a provenance-tagged snapshot."""
    return f"urn:provenance:{product_id}:{source_type}:sha256:{sha256_digest}"


def resolve_local_path(location: str, base_dir: Path | None = None) -> Path:
    """Resolve a local file path or file:// URI relative to base_dir."""
    parsed = urlparse(location)
    if parsed.scheme == "file":
        raw_path = Path(url2pathname(parsed.path))
    elif parsed.scheme in ("", "c", "d", "e") or (len(parsed.scheme) == 1 and parsed.scheme.isalpha()):
        raw_path = Path(location)
    else:
        raise ConnectorError(f"Expected a local filesystem path, got '{location}'.")

    if not raw_path.is_absolute() and base_dir is not None:
        raw_path = base_dir / raw_path
    resolved = raw_path.resolve()
    if not resolved.exists():
        raise ConnectorError(f"Source file does not exist: {resolved}")
    return resolved


def validate_readonly_sql(sql: str) -> str:
    """Validate that a SQLite query is a single read-only SELECT or WITH statement."""
    if not sql or not sql.strip():
        raise UnsafeQueryError("SQL query must not be empty.")

    stripped = sql.strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    if not stripped:
        raise UnsafeQueryError("SQL query must not be empty.")

    # Strip comments only for structural inspection; reject embedded semicolons to block multi-statement injection.
    without_comments = _SQL_BLOCK_COMMENT_RE.sub(" ", _SQL_LINE_COMMENT_RE.sub(" ", stripped))
    # Reject string literals containing semicolons? Keep simple and strict: disallow semicolons outside trailing terminator.
    if ";" in without_comments:
        raise UnsafeQueryError("Multiple SQL statements are not allowed.")

    tokens = [tok.upper() for tok in _SQL_KEYWORD_RE.findall(without_comments)]
    if not tokens:
        raise UnsafeQueryError("SQL query contains no recognizable keywords.")

    if tokens[0] not in {"SELECT", "WITH"}:
        raise UnsafeQueryError("Only read-only SELECT or WITH ... SELECT queries are allowed.")

    forbidden_found = _FORBIDDEN_SQL_KEYWORDS.intersection(tokens)
    if forbidden_found:
        joined = ", ".join(sorted(forbidden_found))
        raise UnsafeQueryError(f"Forbidden SQL keyword(s) in read-only query: {joined}.")

    return stripped


def apply_row_filters(
    records: Sequence[dict[str, Any]],
    filters: dict[str, Any] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Filter records by exact key/value match (case-insensitive for strings) and paginate."""
    if offset < 0:
        raise ValueError("offset must be >= 0.")
    if limit is not None and limit < 0:
        raise ValueError("limit must be >= 0.")

    filtered: list[dict[str, Any]] = []
    for row in records:
        if filters and not _row_matches_filters(row, filters):
            continue
        filtered.append(dict(row))

    if offset:
        filtered = filtered[offset:]
    if limit is not None:
        filtered = filtered[:limit]
    return filtered


def _row_matches_filters(row: dict[str, Any], filters: dict[str, Any]) -> bool:
    for key, expected in filters.items():
        if key not in row:
            return False
        actual = row[key]
        if isinstance(actual, str) and isinstance(expected, str):
            if actual.lower() != expected.lower():
                return False
        elif str(actual) != str(expected) and actual != expected:
            return False
    return True


def _infer_columns(records: Sequence[dict[str, Any]], schema_fields: Sequence[str]) -> tuple[str, ...]:
    if records:
        seen: list[str] = []
        seen_set: set[str] = set()
        for row in records:
            for key in row.keys():
                if key not in seen_set:
                    seen_set.add(key)
                    seen.append(str(key))
        return tuple(seen)
    return tuple(schema_fields)


def read_csv_product(
    product: DataProduct,
    base_dir: Path | None = None,
    filters: dict[str, Any] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> ProvenanceRecord:
    """Load a CSV data product and attach source SHA-256 provenance."""
    path = resolve_local_path(product.location, base_dir=base_dir)
    raw_bytes = path.read_bytes()
    source_sha256 = compute_sha256_bytes(raw_bytes)

    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(text.splitlines())
    all_rows = [dict(row) for row in reader]
    columns = tuple(reader.fieldnames or _infer_columns(all_rows, product.schema_fields))

    selected_rows = apply_row_filters(all_rows, filters=filters, limit=limit, offset=offset)
    payload_sha256 = source_sha256 if (not filters and offset == 0 and limit is None) else compute_sha256_records(selected_rows)

    provenance = SourceProvenance(
        product_id=product.id,
        source_type="csv",
        source_uri=path.as_uri(),
        citation_uri=build_citation_uri(product.id, payload_sha256, "csv"),
        sha256=payload_sha256,
        extracted_at=utc_now_iso(),
        row_count=len(selected_rows),
        query=json.dumps({"filters": filters, "limit": limit, "offset": offset}) if (filters or limit is not None or offset) else None,
        metadata={
            "source_file_sha256": source_sha256,
            "total_source_rows": len(all_rows),
            "byte_size": len(raw_bytes),
        },
    )
    return ProvenanceRecord(
        product=product,
        provenance=provenance,
        columns=columns,
        records=tuple(selected_rows),
    )


def read_json_product(
    product: DataProduct,
    base_dir: Path | None = None,
    filters: dict[str, Any] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> ProvenanceRecord:
    """Load a JSON or JSONL data product and attach source SHA-256 provenance."""
    path = resolve_local_path(product.location, base_dir=base_dir)
    raw_bytes = path.read_bytes()
    source_sha256 = compute_sha256_bytes(raw_bytes)
    text = raw_bytes.decode("utf-8-sig")

    is_jsonl = product.source_type == "jsonl" or path.suffix.lower() == ".jsonl"
    all_rows = _parse_json_records(text, is_jsonl=is_jsonl)
    columns = _infer_columns(all_rows, product.schema_fields)

    selected_rows = apply_row_filters(all_rows, filters=filters, limit=limit, offset=offset)
    payload_sha256 = source_sha256 if (not filters and offset == 0 and limit is None) else compute_sha256_records(selected_rows)

    provenance = SourceProvenance(
        product_id=product.id,
        source_type="jsonl" if is_jsonl else "json",
        source_uri=path.as_uri(),
        citation_uri=build_citation_uri(product.id, payload_sha256, "jsonl" if is_jsonl else "json"),
        sha256=payload_sha256,
        extracted_at=utc_now_iso(),
        row_count=len(selected_rows),
        query=json.dumps({"filters": filters, "limit": limit, "offset": offset}) if (filters or limit is not None or offset) else None,
        metadata={
            "source_file_sha256": source_sha256,
            "total_source_rows": len(all_rows),
            "byte_size": len(raw_bytes),
        },
    )
    return ProvenanceRecord(
        product=product,
        provenance=provenance,
        columns=columns,
        records=tuple(selected_rows),
    )


def _parse_json_records(text: str, is_jsonl: bool) -> list[dict[str, Any]]:
    if is_jsonl:
        rows: list[dict[str, Any]] = []
        for idx, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            parsed_line = json.loads(stripped)
            if not isinstance(parsed_line, dict):
                raise ConnectorError(f"JSONL line {idx} must be a JSON object.")
            rows.append(parsed_line)
        return rows

    parsed = json.loads(text)
    return _normalize_json_container(parsed)


def _normalize_json_container(parsed: Any) -> list[dict[str, Any]]:
    if isinstance(parsed, list):
        return [item if isinstance(item, dict) else {"value": item} for item in parsed]
    if isinstance(parsed, dict):
        for key in ("records", "data", "items", "results", "rows"):
            candidate = parsed.get(key)
            if isinstance(candidate, list):
                return [item if isinstance(item, dict) else {"value": item} for item in candidate]
        return [parsed]
    raise ConnectorError("JSON payload must be a JSON object or array.")


def _sqlite_readonly_authorizer(
    action: int,
    arg1: str | None,
    arg2: str | None,
    db_name: str | None,
    trigger_name: str | None,
) -> int:
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    if action in allowed:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def read_sqlite_product(
    product: DataProduct,
    query: str | None = None,
    params: Sequence[Any] | None = None,
    base_dir: Path | None = None,
    filters: dict[str, Any] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> ProvenanceRecord:
    """Execute a validated read-only SELECT query against a SQLite database."""
    path = resolve_local_path(product.location, base_dir=base_dir)
    raw_sql = product.default_query if query is None else query
    sql_to_run = validate_readonly_sql(raw_sql or "")

    source_sha256 = compute_sha256_bytes(path.read_bytes())
    sqlite_uri = f"{path.as_uri()}?mode=ro"

    conn = sqlite3.connect(sqlite_uri, uri=True)
    try:
        conn.set_authorizer(_sqlite_readonly_authorizer)
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(sql_to_run, tuple(params or ()))
        col_names = tuple(desc[0] for desc in (cursor.description or ()))
        raw_rows = [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as exc:
        raise ConnectorError(f"SQLite read-only execution failed: {exc}") from exc
    finally:
        conn.close()

    selected_rows = apply_row_filters(raw_rows, filters=filters, limit=limit, offset=offset)
    payload_sha256 = compute_sha256_records(selected_rows)
    columns = col_names or _infer_columns(selected_rows, product.schema_fields)

    provenance = SourceProvenance(
        product_id=product.id,
        source_type="sqlite",
        source_uri=path.as_uri(),
        citation_uri=build_citation_uri(product.id, payload_sha256, "sqlite"),
        sha256=payload_sha256,
        extracted_at=utc_now_iso(),
        row_count=len(selected_rows),
        query=sql_to_run,
        metadata={
            "source_file_sha256": source_sha256,
            "total_query_rows": len(raw_rows),
            "read_only": True,
        },
    )
    return ProvenanceRecord(
        product=product,
        provenance=provenance,
        columns=columns,
        records=tuple(selected_rows),
    )


def read_api_snapshot_product(
    product: DataProduct,
    filters: dict[str, Any] | None = None,
    limit: int | None = None,
    offset: int = 0,
    timeout: float = 15.0,
    opener: Callable[..., Any] | None = None,
) -> ProvenanceRecord:
    """Fetch a JSON snapshot from a public HTTP(S) API and attach SHA-256 provenance."""
    parsed_url = urlparse(product.location)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        raise ConnectorError(f"API connector requires an http(s) URL, got '{product.location}'.")

    fetch_fn = opener or urlopen
    request = Request(
        product.location,
        headers={
            "Accept": "application/json",
            "User-Agent": "mcp-provenance-data-wrapper/0.1.0",
        },
    )

    try:
        with fetch_fn(request, timeout=timeout) as response:
            raw_bytes: bytes = response.read()
            status_code = getattr(response, "status", 200)
            content_type = ""
            headers = getattr(response, "headers", None)
            if headers is not None and hasattr(headers, "get"):
                content_type = str(headers.get("Content-Type", ""))
    except Exception as exc:
        raise ConnectorError(f"Failed to fetch public API snapshot from '{product.location}': {exc}") from exc

    raw_sha256 = compute_sha256_bytes(raw_bytes)
    try:
        parsed_json = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConnectorError(f"API response from '{product.location}' is not valid UTF-8 JSON: {exc}") from exc

    all_rows = _normalize_json_container(parsed_json)
    selected_rows = apply_row_filters(all_rows, filters=filters, limit=limit, offset=offset)
    payload_sha256 = raw_sha256 if (not filters and offset == 0 and limit is None) else compute_sha256_records(selected_rows)
    columns = _infer_columns(selected_rows, product.schema_fields)

    provenance = SourceProvenance(
        product_id=product.id,
        source_type="api",
        source_uri=product.location,
        citation_uri=build_citation_uri(product.id, payload_sha256, "api"),
        sha256=payload_sha256,
        extracted_at=utc_now_iso(),
        row_count=len(selected_rows),
        query=json.dumps({"filters": filters, "limit": limit, "offset": offset}) if (filters or limit is not None or offset) else None,
        metadata={
            "raw_response_sha256": raw_sha256,
            "http_status": status_code,
            "content_type": content_type,
            "total_source_rows": len(all_rows),
            "byte_size": len(raw_bytes),
        },
    )
    return ProvenanceRecord(
        product=product,
        provenance=provenance,
        columns=columns,
        records=tuple(selected_rows),
    )


def load_product_data(
    product: DataProduct,
    base_dir: Path | None = None,
    query: str | None = None,
    params: Sequence[Any] | None = None,
    filters: dict[str, Any] | None = None,
    limit: int | None = None,
    offset: int = 0,
    opener: Callable[..., Any] | None = None,
) -> ProvenanceRecord:
    """Dispatch loading a DataProduct to its corresponding source connector."""
    if product.source_type == "csv":
        return read_csv_product(product, base_dir=base_dir, filters=filters, limit=limit, offset=offset)
    if product.source_type in {"json", "jsonl"}:
        return read_json_product(product, base_dir=base_dir, filters=filters, limit=limit, offset=offset)
    if product.source_type == "sqlite":
        return read_sqlite_product(
            product,
            query=query,
            params=params,
            base_dir=base_dir,
            filters=filters,
            limit=limit,
            offset=offset,
        )
    if product.source_type == "api":
        return read_api_snapshot_product(
            product,
            filters=filters,
            limit=limit,
            offset=offset,
            opener=opener,
        )
    raise ConnectorError(f"Unsupported source_type '{product.source_type}'.")
