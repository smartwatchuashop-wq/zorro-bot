# Rozumni Rechi V7 — automatic catalogue maintenance

Uses the live consultant's existing public.catalog_products and public.product_search
tables, not rr_ai.product or a second catalog. WooCommerce is the source of
truth for sellable products regardless of supplier. A Woo product ID is the
catalog identity; a new supplier must import products with stable Woo IDs and
globally unique SKUs (e.g. supplier prefixes). No direct Best Time requests.

## Safe operation
- Default command: python catalog_maintenance_v8.py (read-only preview).
- DB-only status: python catalog_maintenance_v8.py --status (requires both restricted
  DB URLs, but no Woo or Gemini credentials).
- Explicit write: python catalog_maintenance_v8.py --apply
- Optional incremental embeddings: python catalog_maintenance_v8.py --apply --index-limit 50 --rpm 60
- Only new/stale model+document+hash matches are queued; existing vectors are
  not rewritten. Prices, stock, photos and links are excluded from searchable
  document hashes. No full re-embedding. 100 paid requests maximum per invocation;
  one server maintenance job at a time with a session advisory lock before any
  Woo fetch; concurrent jobs return busy without fetching or writing. A failed fetch/validation stops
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
  RR_GEMINI_API_KEY only when indexing is explicitly enabled. Both maintenance
  DB URLs must be direct (not -pooler), explicit PostgreSQL URLs with
  sslmode=verify-full and a trusted CA configured on the runtime. Use the
  exact same host, port and database with different restricted roles. Status
  and indexing reject another endpoint/branch before connecting. Index read
  access is checked before any Woo fetch or catalogue write. Install dependencies via rr_v7/requirements.txt.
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

## Scheduler handoff
For each client, install the same code in a private server directory with its
own virtual environment and credentials supplied by the hosting provider.
Use the explicit commands above from that directory; never store URLs with
passwords or API keys in the repo, cron command text, or the public webroot.
First run --status, then a preview and review the counts. Only after acceptance
run --apply --index-limit 10 --rpm 20 for a small isolated staging test. A failed
index call stops that invocation instead of retrying paid requests; data already
saved stays saved and the next run resumes the remaining queue. The sync phase
commits independently, so check last_success and pending together. A job returning
busy is skipped, not queued again immediately.

2027-01-01: refreshed read-only Neon check, 1103 published / 761 available /
0 pending. Added preflight, full maintenance lock, read-only status and tests.
The original production data and vectors were not written. No schedule enabled.

Preview additionally breaks down the current snapshot by configured SKU prefix
(e.g. BT, GE). New, changed-document, commercial-only, unchanged, published
and available counts are reported per group. Unrecognized or missing prefixes
are reported as unassigned, not discarded. Prefix groups are an import diagnostic,
not confirmed supplier identity; missing products are reported in the global
count. This grouping does not change the document format or embeddings.

## Single scheduled job (automatic mode)
- `python catalog_maintenance_v8.py --auto` previews the chosen mode.
- `python catalog_maintenance_v8.py --auto --apply` updates data, never calls Gemini.
- `python catalog_maintenance_v8.py --auto --apply --index-limit 10 --rpm 20`
  additionally processes at most 10 pending embeddings per invocation. Keep this
  budget off until authorized and tested. Unchanged products need no requests.
- Run after the existing supplier-to-Woo synchronization. For an ordinary run,
  fetch only IDs, SKUs, product types, prices and availability, not descriptions,
  photos or attributes. Full snapshot instead when no successful full run exists,
  the last full run is at least 24 hours old, or the lightweight snapshot detects
  added/removed products, changed SKUs or changed product type. Full snapshot
  guards still apply. One session lock covers all phases; both write paths share
  the transaction lock. Content-only edits are picked up at the daily full run.
- `--commercial-only` is a strict independent diagnostic/refresh mode: on any
  identity change it reports that a full run is needed, and an explicit write
  fails closed. This mode never changes search content or calls Gemini.
- Commercial-only updates write ONLY price, available, stock_quantity and
  updated_at in the existing rows, plus a source-coded successful run record.
  It does not rewrite the indexed document or its hash. Both source types use
  the same freshness check to reject older snapshots; full-run due calculation
  uses only full-run timestamps. No Woo writes or supplier calls in either mode.

2027-01-01 live read-only audit: 12 Woo REST pages, 1103 unique published IDs,
1103 Neon published IDs, all IDs/SKUs/types matched. 1 price difference, 31 stock
and availability differences (32 distinct affected rows); Woo eligible 780 vs
Neon 761. Actual Python commercial planning on these snapshots returned
32 changes, no new/missing IDs, no full fallback required. No DB or Woo data was
written. Render staging has no maintenance secrets or cron service configured;
its web-service credentials are kept separate. Dedicated restricted sync role
and runtime access still require provisioning. Current Render cron documentation
states a minimum $1/month per cron service, additional compute by usage; prefer
existing Hostik scheduler if supported without additional cost. Do not activate
paid infrastructure without approval.

## HOSTiQ / Linux scheduler adapter

Use Python 3.12, a dedicated virtualenv and an application directory outside
public_html. Install only httpx and psycopg[binary] from the maintenance
requirements. In a private interactive terminal, use
`python maintenance_runner_v8.py setup` to store the two restricted DB URLs
and Woo read-only credentials; the Gemini key can be left blank until paid
indexing is approved. Set a validated RR_STORE_PROFILE_JSON before setup for
a non-default merchant. The existing configuration is never overwritten.
The adapter stores the configuration under the user's home in
.rr-catalog-maintenance/credentials.json with directory/file modes 0700/0600.
Use a separate OS account per client (or separate deployments); the file
contains secrets accessible to processes running as that same account.
Never place it in a public site directory or copy it to a repository.
Do not use owner credentials. Credential provisioning remains separate.

Run status and preview manually first:
- `python maintenance_runner_v8.py status`
- `python maintenance_runner_v8.py preview`

Only after a successful staging and read-only production validation, use
`python maintenance_runner_v8.py apply` (zero Gemini requests). An explicit
`--index-limit 10` enables the bounded incremental model calls at 20 rpm.
For cron, use absolute interpreter and script paths, and a private log
destination with log rotation. No cron is created by this adapter.

HOSTiQ account diagnostic 2027-01-01: Python 3.12.16 available, Gemini
HTTPS reachable (HTTP 404 on root, no authentication/model call), Neon
direct TCP port 5432 times out over IPv4; shared hosting support confirmed
outbound restriction by default, exception referred to technical department.
No changes to hosting, data or scheduled jobs made.
