import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

export type SourceType = "csv" | "json" | "jsonl" | "sqlite" | "api";

export interface DataProduct {
  id: string;
  name: string;
  description: string;
  source_type: SourceType;
  location: string;
  default_query?: string | null;
  owner?: string;
  license?: string;
  tags?: string[];
  schema_fields?: string[];
  expected_sha256?: string | null;
}

export interface SourceProvenance {
  product_id: string;
  source_type: SourceType;
  source_uri: string;
  citation_uri: string;
  sha256: string;
  extracted_at: string;
  row_count: number;
  query: string | null;
  metadata: Record<string, unknown>;
}

export interface ProvenanceRecord {
  product: DataProduct;
  provenance: SourceProvenance;
  columns: string[];
  records: Record<string, unknown>[];
}

export interface VerificationReport {
  verified: boolean;
  has_baseline: boolean;
  product_id: string;
  source_type: SourceType;
  source_uri: string;
  actual_sha256: string;
  expected_sha256: string | null;
  hash_matches: boolean | null;
  actual_citation_uri: string;
  expected_citation_uri: string | null;
  citation_uri_matches: boolean | null;
  row_count: number;
  checked_at: string;
}

const FORBIDDEN_SQL_KEYWORDS = new Set([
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
]);

export function computeSha256Bytes(payload: Uint8Array | string): string {
  return createHash("sha256").update(payload).digest("hex");
}

export function buildCitationUri(
  productId: string,
  sha256Digest: string,
  sourceType: SourceType,
): string {
  return `urn:provenance:${productId}:${sourceType}:sha256:${sha256Digest}`;
}

export function validateReadonlySql(sql: string): string {
  const trimmed = sql.trim().replace(/;+\s*$/, "").trim();
  if (!trimmed) {
    throw new Error("SQL query must not be empty.");
  }
  const withoutComments = trimmed
    .replace(/--[^\r\n]*/g, " ")
    .replace(/\/\*[\s\S]*?\*\//g, " ");
  if (withoutComments.includes(";")) {
    throw new Error("Multiple SQL statements are not allowed.");
  }
  const tokens = (withoutComments.match(/\b[A-Za-z_]+\b/g) ?? []).map((t) =>
    t.toUpperCase(),
  );
  if (tokens.length === 0 || (tokens[0] !== "SELECT" && tokens[0] !== "WITH")) {
    throw new Error("Only read-only SELECT or WITH ... SELECT queries are allowed.");
  }
  for (const token of tokens) {
    if (FORBIDDEN_SQL_KEYWORDS.has(token)) {
      throw new Error(`Forbidden SQL keyword in read-only query: ${token}.`);
    }
  }
  return trimmed;
}

export function parseCsvRecords(csvText: string): {
  columns: string[];
  records: Record<string, string>[];
} {
  const lines = csvText
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0);
  if (lines.length === 0) {
    return { columns: [], records: [] };
  }
  const splitCsvLine = (line: string): string[] => {
    const cells: string[] = [];
    let current = "";
    let inQuotes = false;
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (ch === '"') {
        if (inQuotes && line[i + 1] === '"') {
          current += '"';
          i += 1;
        } else {
          inQuotes = !inQuotes;
        }
      } else if (ch === "," && !inQuotes) {
        cells.push(current);
        current = "";
      } else {
        current += ch;
      }
    }
    cells.push(current);
    return cells;
  };

  const columns = splitCsvLine(lines[0]);
  const records = lines.slice(1).map((line) => {
    const values = splitCsvLine(line);
    const row: Record<string, string> = {};
    columns.forEach((col, idx) => {
      row[col] = values[idx] ?? "";
    });
    return row;
  });
  return { columns, records };
}

export class TsProvenanceCatalog {
  private readonly products = new Map<string, DataProduct>();

  constructor(
    products: DataProduct[],
    private readonly baseDir: string,
  ) {
    for (const product of products) {
      this.products.set(product.id, product);
    }
  }

  static async fromManifest(manifestPath: string): Promise<TsProvenanceCatalog> {
    const resolved = path.resolve(manifestPath);
    const raw = JSON.parse(await readFile(resolved, "utf-8")) as
      | { products?: DataProduct[] }
      | DataProduct[];
    const list = Array.isArray(raw) ? raw : (raw.products ?? []);
    return new TsProvenanceCatalog(list, path.dirname(resolved));
  }

  listProducts(tag?: string, sourceType?: SourceType): DataProduct[] {
    let items = Array.from(this.products.values());
    if (tag) {
      const normalized = tag.toLowerCase();
      items = items.filter((p) =>
        (p.tags ?? []).some((t) => t.toLowerCase() === normalized),
      );
    }
    if (sourceType) {
      items = items.filter((p) => p.source_type === sourceType);
    }
    return items;
  }

  getProduct(productId: string): DataProduct {
    const product = this.products.get(productId);
    if (!product) {
      throw new Error(`Unknown data product '${productId}'.`);
    }
    return product;
  }

  async queryProduct(
    productId: string,
    options?: {
      filters?: Record<string, string | number | boolean>;
      limit?: number;
      offset?: number;
    },
  ): Promise<ProvenanceRecord> {
    const product = this.getProduct(productId);
    const offset = options?.offset ?? 0;
    const limit = options?.limit;
    const filters = options?.filters;

    let rawBytes: Uint8Array;
    let sourceUri: string;
    let columns: string[] = [];
    let allRows: Record<string, unknown>[] = [];

    if (product.source_type === "api") {
      const response = await fetch(product.location, {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        throw new Error(`API fetch failed (${response.status}): ${product.location}`);
      }
      rawBytes = new Uint8Array(await response.arrayBuffer());
      sourceUri = product.location;
      const parsed = JSON.parse(new TextDecoder().decode(rawBytes)) as unknown;
      allRows = Array.isArray(parsed)
        ? (parsed as Record<string, unknown>[])
        : [parsed as Record<string, unknown>];
      columns = allRows.length > 0 ? Object.keys(allRows[0]) : (product.schema_fields ?? []);
    } else if (product.source_type === "csv" || product.source_type === "json" || product.source_type === "jsonl") {
      const resolvedPath = path.resolve(this.baseDir, product.location);
      rawBytes = new Uint8Array(await readFile(resolvedPath));
      sourceUri = pathToFileURL(resolvedPath).href;
      const text = new TextDecoder().decode(rawBytes);

      if (product.source_type === "csv") {
        const parsed = parseCsvRecords(text);
        columns = parsed.columns;
        allRows = parsed.records;
      } else if (product.source_type === "jsonl") {
        allRows = text
          .split(/\r?\n/)
          .filter((l) => l.trim().length > 0)
          .map((l) => JSON.parse(l) as Record<string, unknown>);
        columns = allRows.length > 0 ? Object.keys(allRows[0]) : (product.schema_fields ?? []);
      } else {
        const parsed = JSON.parse(text) as unknown;
        allRows = Array.isArray(parsed)
          ? (parsed as Record<string, unknown>[])
          : [parsed as Record<string, unknown>];
        columns = allRows.length > 0 ? Object.keys(allRows[0]) : (product.schema_fields ?? []);
      }
    } else {
      throw new Error(
        `SQLite execution in the TypeScript template requires wiring a sqlite driver (e.g. better-sqlite3); validated SQL helper is available via validateReadonlySql.`,
      );
    }

    const sourceSha256 = computeSha256Bytes(rawBytes);
    let filtered = allRows;
    if (filters) {
      filtered = filtered.filter((row) =>
        Object.entries(filters).every(
          ([k, v]) => String(row[k] ?? "").toLowerCase() === String(v).toLowerCase(),
        ),
      );
    }
    const sliced =
      limit !== undefined ? filtered.slice(offset, offset + limit) : filtered.slice(offset);
    const isUnfiltered = !filters && offset === 0 && limit === undefined;
    const payloadSha256 = isUnfiltered
      ? sourceSha256
      : computeSha256Bytes(JSON.stringify(sliced));

    const provenance: SourceProvenance = {
      product_id: product.id,
      source_type: product.source_type,
      source_uri: sourceUri,
      citation_uri: buildCitationUri(product.id, payloadSha256, product.source_type),
      sha256: payloadSha256,
      extracted_at: new Date().toISOString(),
      row_count: sliced.length,
      query: isUnfiltered ? null : JSON.stringify({ filters, limit, offset }),
      metadata: {
        source_file_sha256: sourceSha256,
        total_source_rows: allRows.length,
        byte_size: rawBytes.byteLength,
      },
    };

    return { product, provenance, columns, records: sliced };
  }

  async verifyCitation(
    productId: string,
    expectedSha256?: string,
    expectedCitationUri?: string,
  ): Promise<VerificationReport> {
    const product = this.getProduct(productId);
    const result = await this.queryProduct(productId);
    const targetSha = (expectedSha256 ?? product.expected_sha256 ?? "").trim().toLowerCase() || null;
    const targetUri = expectedCitationUri?.trim() || null;
    const hashMatches = targetSha === null ? null : result.provenance.sha256.toLowerCase() === targetSha;
    const uriMatches = targetUri === null ? null : result.provenance.citation_uri === targetUri;
    const hasBaseline = targetSha !== null || targetUri !== null;
    const verified = hasBaseline && (hashMatches ?? true) && (uriMatches ?? true);

    return {
      verified,
      has_baseline: hasBaseline,
      product_id: product.id,
      source_type: result.provenance.source_type,
      source_uri: result.provenance.source_uri,
      actual_sha256: result.provenance.sha256,
      expected_sha256: targetSha,
      hash_matches: hashMatches,
      actual_citation_uri: result.provenance.citation_uri,
      expected_citation_uri: targetUri,
      citation_uri_matches: uriMatches,
      row_count: result.provenance.row_count,
      checked_at: new Date().toISOString(),
    };
  }
}
