import path from "node:path";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";

import { SourceType, TsProvenanceCatalog } from "./provenance.js";

const manifestArg =
  process.env.PROVENANCE_MANIFEST ??
  path.resolve(process.cwd(), "../examples/products_manifest.json");

async function main(): Promise<void> {
  const catalog = await TsProvenanceCatalog.fromManifest(manifestArg);

  const server = new McpServer({
    name: "mcp-provenance-data-wrapper-ts",
    version: "0.1.0",
  });

  server.tool(
    "list_data_products",
    "List all registered provenance-tracked data products in the catalog.",
    {
      tag: z.string().optional(),
      source_type: z.enum(["csv", "json", "jsonl", "sqlite", "api"]).optional(),
    },
    async ({ tag, source_type }) => {
      const products = catalog.listProducts(tag, source_type as SourceType | undefined);
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify({ count: products.length, products }, null, 2),
          },
        ],
      };
    },
  );

  server.tool(
    "query_data_product",
    "Query a data product and return records tagged with SHA-256 hash and citation URI.",
    {
      product_id: z.string().min(1),
      filters: z.record(z.union([z.string(), z.number(), z.boolean()])).optional(),
      limit: z.number().int().min(0).optional(),
      offset: z.number().int().min(0).optional(),
    },
    async ({ product_id, filters, limit, offset }) => {
      const record = await catalog.queryProduct(product_id, { filters, limit, offset });
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(record, null, 2),
          },
        ],
      };
    },
  );

  server.tool(
    "inspect_provenance",
    "Inspect source URI, SHA-256 digest, and canonical citation URI for a data product.",
    {
      product_id: z.string().min(1),
    },
    async ({ product_id }) => {
      const record = await catalog.queryProduct(product_id);
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(record.provenance, null, 2),
          },
        ],
      };
    },
  );

  server.tool(
    "verify_citation_hash",
    "Verify a data product against an expected SHA-256 digest or citation URI.",
    {
      product_id: z.string().min(1),
      expected_sha256: z.string().optional(),
      expected_citation_uri: z.string().optional(),
    },
    async ({ product_id, expected_sha256, expected_citation_uri }) => {
      const report = await catalog.verifyCitation(
        product_id,
        expected_sha256,
        expected_citation_uri,
      );
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(report, null, 2),
          },
        ],
      };
    },
  );

  server.resource("catalog", "provenance://catalog", async (uri) => ({
    contents: [
      {
        uri: uri.href,
        mimeType: "application/json",
        text: JSON.stringify({ products: catalog.listProducts() }, null, 2),
      },
    ],
  }));

  const transport = new StdioServerTransport();
  await server.connect(transport);
}

main().catch((err) => {
  console.error("Failed to start TypeScript MCP server:", err);
  process.exit(1);
});
