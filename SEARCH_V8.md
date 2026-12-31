# Rozumni Rechi: hybrid search stage

Search module `search_v8.py` reads the existing Neon public.catalog_products and
public.product_search tables. It does not use the old rr_ai.product prototype.
No schema change is required. At ~1100 items exact cosine retrieval over the
eligible subset is intentional; benchmark with larger catalogs before adopting
filtered approximate HNSW search.

- Strict published, in-stock, UAH, positive price filters; optional maximum price
  and exact category filter.
- Exact BT supplier SKU lookup does not substitute a different SKU.
- FTS, trigram name/vendor and cosine ranked lists are combined via weighted RRF.
- The vector must match the document, current content hash, and index model
  gemini-embedding-2:768:rr-v1. Price/stock updates do not require new vectors.
- No result contains supplier prices, private data, or raw vectors.
- SQL parameters are bound, never string-interpolated in application code.
- The query embedding helper calls Gemini once and reuses the existing indexer
  protocol and normalization; this is not part of the database search itself.

## Verification
4 unit tests passed. Live read-only SQL checks on the production catalog:
exact BT-3881, below-price exact SKU, nonexistent BT SKU, Skmei <=1500 in men's
category, strap <=400, smart watch <=3000, nonsense lexical query, existing
stored vector retrieval, combined lexical + stored vector, unavailable BT-118.
The stored vectors were used as test fixtures; no new Gemini calls were made.
Threshold (cosine >=0.55) and ranking weights are initial settings, not calibrated
against natural-language production search traffic. Application-level live tests
are opt-in with RR_SEARCH_TEST_DATABASE_URL; not run locally without a DSN.

## Before deployment
Integrate this module into the dedicated RR API, map user intent to validated
price/category and model query, preserve the signed proxy and quotas, use a
select-only catalog role, test real query embeddings with user-authorized API
credentials, verify links, and test with the WordPress staging widget. The
existing ZORRO API must not be changed. Deploy only after staging passes.
