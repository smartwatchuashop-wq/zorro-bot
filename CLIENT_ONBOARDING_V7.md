# V7 merchant onboarding — isolated deployments, shared engine

## What is configurable now
One public profile defines the shop ID, display name, HTTPS canonical domain,
product niche, watch/general category mode, exact category names/aliases,
supplier SKU prefixes (prefix + numeric code), FAQ text and same-domain
links, widget quick questions and accent colors. The present V7 chat, retrieval,
filters, embeddings, state, quotas, cards and mobile repair remain in place.
The existing Rozumni Rechi deployment keeps its current defaults, without
a new mandatory environment variable.

1. Copy client_profiles/example.json into a private project config; replace
   example values with verified values from the actual merchant. FAQ may
   remain empty until the client's policy pages have been verified.
2. Run: python configure_client_v7.py merchant.json new-merchant-package
   The command creates a new folder (never overwrites) containing a configured
   widget, proxy, public profile JSON for Render, WordPress configuration example
   and bootstrap SQL for a **NEW EMPTY DATABASE ONLY**.
3. Provision one isolated database per client; create a fresh staging branch
   there first. Run generated bootstrap SQL only in the new database after
   reviewing it. Do not run the bootstrap on the existing shop. It includes an
   identity marker. The new client's read, quota, sync and index connections must
   verify the exact shop_id and origin. A mismatched marker fails closed.
4. Provision separate restricted database roles: no owner credentials at runtime.
   - All four roles need CONNECT, USAGE on rr_ai, SELECT rr_ai.shop_identity,
     and USAGE on public where applicable. No role may update the identity.
   - Read: SELECT public.catalog_products and public.product_search.
   - Quota: SELECT/INSERT/UPDATE on rr_ai.request_nonce and request_quota.
     A separately authorized cleanup role needs DELETE for expired records.
   - Sync: SELECT/INSERT/UPDATE on public.catalog_products, SELECT/INSERT
     on public.catalog_sync_runs, USAGE on its identity sequence if required.
   - Index: SELECT public.catalog_products and SELECT/INSERT/UPDATE
     public.product_search; direct connection for the advisory lock.
   Use individual role passwords, verified TLS and no cross-merchant grants.
5. Deploy the SAME V7 engine to a separate staging Render service. Use
   rr_v7/requirements.txt and uvicorn rr_v7.api:app --host 0.0.0.0 --port $PORT.
   Paste generated RR_STORE_PROFILE_JSON.txt as RR_STORE_PROFILE_JSON.
   Set independent RR_READ_DATABASE_URL, RR_QUOTA_DATABASE_URL,
   RR_PROXY_SECRET, RR_GEMINI_API_KEY, RR_STATUS_TOKEN, explicit model/budget
   settings as appropriate. Never expose secrets to the widget or commit them.
6. Configure the matching WordPress staging origin, server URL and shared
   secret in private wp-config.php. Generated proxy defaults to the original
   shop for backwards compatibility; new shops MUST set RR_AI_STORE_ORIGIN.
   Use the matching generated widget; it hides itself on a mismatched domain
   and permits links only to that exact host. Callback remains off pending
   verified contact/privacy configuration and merchant approval.
7. For WooCommerce, use separate read-only REST API credentials and
   catalog_maintenance_v8.py. Preview first, then sync and bounded indexing
   on the staging DB; no repeat vectorization for price/stock-only changes.
   A supplier is imported into Woo with unique stable Woo IDs and SKU
   prefixes, then indexed as new products rather than replacing the catalog.
8. Before publication, test actual shop FAQ, domain links, price/stock,
   categories, filters, product cards, current-product detection, mobile
   keyboard/scroll, rate-limit, and followups. Review per-client cost limits
   and schedule only when credentials and dry-run are verified.

## Boundaries of this first reusable version
- Ukrainian + UAH, WooCommerce simple products, separate service/database per
  client. Not a shared multi-tenant database or self-service SaaS yet.
- The original specialized watch filters, material and health/waterproofing
  safeguards are retained; other niches need their own structured filter and
  compatibility tests. General mode avoids applying watch-specific category
  heuristics. Additional platforms (Horoshop, Shopify, OpenCart etc.) need
  separate catalog and page adapters rather than altering the core.
- New customer schema generated locally and compared to existing catalog
  constraints; actual creation/test of a new database remains pending.
- Existing Rozumni Rechi profile is grandfathered without identity marker
  until a separate tested migration, preserving existing infrastructure.
- Local profile tests cover invalid configuration, foreign links, alternate
  merchant categories, SKU prefixes, FAQ isolation, identity mismatch,
  bootstrap generation, script injection escaping and no overwrite. Node
  checks widget JS safety; real PHP runtime and full browser/mobile tests not
  yet executed in this environment. No existing production settings changed.
