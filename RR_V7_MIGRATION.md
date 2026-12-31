# Rozumni Rechi — migration of existing ZORRO V7
This is an adaptation of the existing original V7 engine and the saved V7 8-second-invite widget, not the smaller V8 search demonstration. Original repository files remain untouched.

## Retained functionality
- V7 orchestration: search, comparison, recommendation, description, clarification, store info, multiple actions, explicit/implicit buyer preferences, rejected products, follow-up context and relative price.
- Hybrid exact, FTS, trigram and vector retrieval with original rank fusion, hard filters, fallback and grounded evidence.
- Frontend V7: mobile visual viewport, 8-second invite, history within a browser tab, product cards, clickable names, compare/similar/details/questions, checkout links to product pages, callback UI (off until configured).
- Adapted to WooCommerce product titles and current Neon catalog, price, availability and URLs. No calls to original ZORRO server.
- Reuse existing 768-dimension Gemini vectors with matching model/content hashes. No re-index required for this migration. Future new/changed product content needs incremental indexing, while price and stock are read live from catalog records.

## Staging only
1. Use a separate Render service from this branch. Build from repo root: `pip install -r rr_v7/requirements.txt`. Start `uvicorn rr_v7.api:app --host 0.0.0.0 --port $PORT`.
2. Set private env vars RR_READ_DATABASE_URL (SELECT-only role), RR_QUOTA_DATABASE_URL (separate permission-limited role), RR_GEMINI_API_KEY, RR_GEMINI_MODEL, RR_PROXY_SECRET, RR_STATUS_TOKEN. Match the already used embedding model. Never use owner role as app connection. Apply migrations/003_rr_v7_request_quota.sql first on a staging Neon branch; grant quota role only access to quota tables. Schedule expiry cleanup; verify relevant indexes and query cost before production.
3. Install wordpress/rr-v7-proxy.php on staging WordPress, define RR_AI_PROXY_SECRET and RR_AI_SERVER_URL in private config. Set origin/host for staging only through an explicit reviewed configuration change; current artifact is locked to canonical production domain to avoid open relay. Do not activate against public traffic until browser tests pass.
4. Install wordpress/rr-v7-widget.html as a GTM custom HTML tag or equivalent WooCommerce footer on staging (one instance), adapt the canonical host for staging. Keep existing UI; do not replace V7 with V8 standalone search.
5. Verify real Gemini responses (budgeted tests), product images, URLs, current product detection, desktop and mobile, compare/refinement, channel limits, privacy and store info. Configure actual delivery/payment/returns from verified WooCommerce pages, not guesses.
6. Callback only after explicit opt-in, new configured manager Telegram channel, and verified privacy policy; both frontend window.RR_V7_CALLBACK_ENABLED and proxy RR_AI_CALLBACK_ENABLED and backend RR_CALLBACK_ENABLED must be enabled deliberately. No production secret is included.
7. Before publishing, confirm automatic catalog synchronization, incremental vector indexing for new/changed content, monitoring, cleanup and rollback. Do not rerun full catalog vectorization.

## Validation
23 automated migration tests (mocked model and DB); actual Neon read-only SQL retrieval queries separately verified with preexisting vectors, no embedding calls. Widget JavaScript syntax checked with Node; actual browser and PHP runtime checks remain required. No production site, database schema or deployed service changed during this code migration.
