# Rozumni Rechi V7 — automatic catalogue maintenance

Uses the live consultant's existing public.catalog_products and public.product_search
tables, not rr_ai.product or a second catalog. WooCommerce is the source of
truth for sellable products regardless of supplier. A Woo product ID is the
catalog identity; a new supplier must import products with stable Woo IDs and
globally unique SKUs (e.g. supplier prefixes). No direct Best Time requests.

## Safe operation
- Default command: python catalog_maintenance_v8.py (read-only preview).
- Explicit write: python catalog_maintenance_v8.py --apply
- Optional incremental embeddings: python catalog_maintenance_v8.py --apply --index-limit 50 --rpm 60
- Only new/stale model+document+hash matches are queued; existing vectors are
  not rewritten. Prices, stock, photos and links are excluded from searchable
  document hashes. No full re-embedding. 100 paid requests maximum per invocation;
  one job at a time with session advisory lock. A failed fetch/validation stops
  before writes or indexing. A changed document during embedding is not inserted.
- Catalogue import uses a transaction; complete pagination, no duplicate ID/SKU,
  no empty snapshot. Stop on unexpectedly large changes (>25% missing or >20%
  existing text changes for catalogs with at least 50 products), review before
  any deliberate full content rewrite. New supplier products may be added
  alongside unchanged products. Missing products become unavailable, not deleted.
- Use separate database roles. Sync role needs SELECT/INSERT/UPDATE on catalog
  products and SELECT/INSERT on catalog_sync_runs (sequence USAGE if applicable);
  no vector writes. Index role has read catalog and SELECT/INSERT/UPDATE on
  product_search only, with a direct verified TLS endpoint. The chat role stays
  read-only. Do not use database owner credentials or expose any key in the widget.
- Required env: RR_WOO_CONSUMER_KEY + RR_WOO_CONSUMER_SECRET (read-only Woo
  REST API), RR_SYNC_DATABASE_URL; additional RR_INDEX_DATABASE_URL and
  RR_GEMINI_API_KEY only when indexing is explicitly enabled. Use a TLS-verified
  DB URL (sslmode=verify-full). Install dependencies via rr_v7/requirements.txt.
- Schedule only after independent staging dry-run, comparing all product IDs
  and hashes with the existing catalog. Test a tiny isolated change and verify
  both the visible data and preserved embeddings. Keep the Windows indexer
  stopped while automatic indexing runs (it predates the server lock).
- Scheduler should run after the established supplier-to-Woo update; use the
  existing host cron if supported without extra cost, otherwise review a separate
  scheduler. Do not charge or activate one automatically. Monitor failed runs
  and pending count; do not call the supplier more frequently.

## Verification
2027-01-01: staging read-only query shows 1103 published, 761 available,
1103 exact current vectors and 0 pending. Live Woo product 8050 normalized to
the same content hash as its Neon row. Local suite verifies price/stock-only
changes, new and altered products, missing products, mass-change guard, zero
paid requests for an empty queue, lock, hard request limit, hash and guarded
writes. Full staging synchronization using separate runtime credentials and actual
scheduler remains pending. No production update or embedding charge incurred.
