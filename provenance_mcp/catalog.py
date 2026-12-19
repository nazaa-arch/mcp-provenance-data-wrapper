"""Product registry, querying, and cryptographic citation verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Sequence

from .connectors import load_product_data, utc_now_iso
from .models import DataProduct, ProvenanceRecord, SourceProvenance


class ProductNotFoundError(KeyError):
    """Raised when a requested product_id is not registered in the catalog."""


class DataCatalog:
    """In-memory and manifest-backed registry of provenance-tracked data products."""

    def __init__(
        self,
        products: Sequence[DataProduct] = (),
        base_dir: Path | None = None,
        manifest_path: Path | None = None,
    ) -> None:
        self._products: dict[str, DataProduct] = {}
        self.base_dir = base_dir
        self.manifest_path = manifest_path
        for product in products:
            self.register(product)

    @classmethod
    def from_manifest(cls, manifest_path: str | Path) -> DataCatalog:
        """Load a DataCatalog from a JSON manifest file."""
        resolved = Path(manifest_path).resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Manifest file not found: {resolved}")
        raw = json.loads(resolved.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw_products = raw.get("products", [])
        elif isinstance(raw, list):
            raw_products = raw
        else:
            raise ValueError("Manifest JSON must be an object with 'products' or a list of products.")

        products = [DataProduct.from_dict(item) for item in raw_products]
        return cls(products=products, base_dir=resolved.parent, manifest_path=resolved)

    def register(self, product: DataProduct) -> None:
        """Register or replace a DataProduct in the catalog."""
        self._products[product.id] = product

    def get_product(self, product_id: str) -> DataProduct:
        """Look up a registered DataProduct by id."""
        if product_id not in self._products:
            raise ProductNotFoundError(f"Unknown data product '{product_id}'.")
        return self._products[product_id]

    def list_products(
        self,
        tag: str | None = None,
        source_type: str | None = None,
    ) -> list[DataProduct]:
        """List registered products, optionally filtered by tag or source_type."""
        results = list(self._products.values())
        if tag:
            normalized_tag = tag.strip().lower()
            results = [p for p in results if any(t.lower() == normalized_tag for t in p.tags)]
        if source_type:
            normalized_type = source_type.strip().lower()
            results = [p for p in results if p.source_type == normalized_type]
        return results

    def query_product(
        self,
        product_id: str,
        query: str | None = None,
        params: Sequence[Any] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
        offset: int = 0,
        opener: Callable[..., Any] | None = None,
    ) -> ProvenanceRecord:
        """Query a data product and return records wrapped with SourceProvenance."""
        product = self.get_product(product_id)
        return load_product_data(
            product,
            base_dir=self.base_dir,
            query=query,
            params=params,
            filters=filters,
            limit=limit,
            offset=offset,
            opener=opener,
        )

    def inspect_provenance(
        self,
        product_id: str,
        query: str | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> SourceProvenance:
        """Compute and return SourceProvenance metadata for a data product."""
        result = self.query_product(product_id=product_id, query=query, opener=opener)
        return result.provenance

    def verify_citation(
        self,
        product_id: str,
        expected_sha256: str | None = None,
        expected_citation_uri: str | None = None,
        query: str | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """Verify current source payload against an expected SHA-256 hash and/or citation URI."""
        product = self.get_product(product_id)
        provenance = self.inspect_provenance(product_id=product_id, query=query, opener=opener)

        target_sha256 = (expected_sha256 or product.expected_sha256 or "").strip().lower() or None
        hash_matches = True if target_sha256 is None else (provenance.sha256.lower() == target_sha256)

        target_uri = expected_citation_uri.strip() if expected_citation_uri else None
        uri_matches = True if target_uri is None else (provenance.citation_uri == target_uri)

        has_baseline = (target_sha256 is not None) or (target_uri is not None)
        verified = has_baseline and hash_matches and uri_matches

        return {
            "verified": verified,
            "has_baseline": has_baseline,
            "product_id": product.id,
            "source_type": provenance.source_type,
            "source_uri": provenance.source_uri,
            "actual_sha256": provenance.sha256,
            "expected_sha256": target_sha256,
            "hash_matches": hash_matches if target_sha256 is not None else None,
            "actual_citation_uri": provenance.citation_uri,
            "expected_citation_uri": target_uri,
            "citation_uri_matches": uri_matches if target_uri is not None else None,
            "row_count": provenance.row_count,
            "checked_at": utc_now_iso(),
        }
