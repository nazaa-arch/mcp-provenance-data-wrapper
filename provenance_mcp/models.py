"""Core data models for provenance-tagged data products."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SUPPORTED_SOURCE_TYPES = frozenset({"csv", "json", "jsonl", "sqlite", "api"})


@dataclass(frozen=True)
class SourceProvenance:
    """Cryptographic and lineage metadata attached to extracted data records."""

    product_id: str
    source_type: str
    source_uri: str
    citation_uri: str
    sha256: str
    extracted_at: str
    row_count: int
    query: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize provenance metadata into a JSON-compatible dictionary."""
        return {
            "product_id": self.product_id,
            "source_type": self.source_type,
            "source_uri": self.source_uri,
            "citation_uri": self.citation_uri,
            "sha256": self.sha256,
            "extracted_at": self.extracted_at,
            "row_count": self.row_count,
            "query": self.query,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class DataProduct:
    """Definition of a registered, provenance-tracked data product."""

    id: str
    name: str
    description: str
    source_type: str
    location: str
    default_query: str | None = None
    owner: str = "unknown"
    license: str = "CC-BY-4.0"
    tags: tuple[str, ...] = ()
    schema_fields: tuple[str, ...] = ()
    expected_sha256: str | None = None

    def __post_init__(self) -> None:
        normalized_type = self.source_type.lower().strip()
        if normalized_type not in SUPPORTED_SOURCE_TYPES:
            raise ValueError(
                f"Unsupported source_type '{self.source_type}'. "
                f"Expected one of: {', '.join(sorted(SUPPORTED_SOURCE_TYPES))}."
            )
        object.__setattr__(self, "source_type", normalized_type)
        if not self.id.strip():
            raise ValueError("DataProduct.id must not be empty.")
        if not self.location.strip():
            raise ValueError("DataProduct.location must not be empty.")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DataProduct:
        """Construct a DataProduct from a manifest dictionary."""
        return cls(
            id=str(raw["id"]),
            name=str(raw.get("name") or raw["id"]),
            description=str(raw.get("description") or ""),
            source_type=str(raw["source_type"]),
            location=str(raw["location"]),
            default_query=raw.get("default_query"),
            owner=str(raw.get("owner") or "unknown"),
            license=str(raw.get("license") or "CC-BY-4.0"),
            tags=tuple(str(tag) for tag in raw.get("tags", ())),
            schema_fields=tuple(str(col) for col in raw.get("schema_fields", ())),
            expected_sha256=raw.get("expected_sha256"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the data product definition into a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "source_type": self.source_type,
            "location": self.location,
            "default_query": self.default_query,
            "owner": self.owner,
            "license": self.license,
            "tags": list(self.tags),
            "schema_fields": list(self.schema_fields),
            "expected_sha256": self.expected_sha256,
        }


@dataclass(frozen=True)
class ProvenanceRecord:
    """Query result payload bundled with its SourceProvenance and product summary."""

    product: DataProduct
    provenance: SourceProvenance
    columns: tuple[str, ...]
    records: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the provenance-tagged result payload into a JSON-compatible dict."""
        return {
            "product": self.product.to_dict(),
            "provenance": self.provenance.to_dict(),
            "columns": list(self.columns),
            "records": [dict(row) for row in self.records],
        }
