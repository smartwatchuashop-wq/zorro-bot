-- Run only in a NEW isolated database for Rozumni Rechi; never in ZORRO production.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS rr_ai;
CREATE TABLE IF NOT EXISTS rr_ai.product (
    site_id bigint PRIMARY KEY, sku text NOT NULL DEFAULT '', name text NOT NULL,
    categories text[] NOT NULL DEFAULT '{}', attributes jsonb NOT NULL DEFAULT '{}',
    description text NOT NULL DEFAULT '', price numeric(14,2) NOT NULL CHECK(price >= 0),
    currency text NOT NULL CHECK(currency = 'UAH'), available boolean NOT NULL,
    url text NOT NULL, image text NOT NULL DEFAULT '', document text NOT NULL,
    content_hash text NOT NULL, synced_at timestamptz NOT NULL DEFAULT now(),
    embedding vector(768), embedding_hash text, embedding_model text
);
CREATE INDEX IF NOT EXISTS rr_product_fts ON rr_ai.product USING gin(to_tsvector('simple',document));
CREATE INDEX IF NOT EXISTS rr_product_trgm ON rr_ai.product USING gin(name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS rr_product_sku ON rr_ai.product(lower(sku));
CREATE INDEX IF NOT EXISTS rr_product_price ON rr_ai.product(price) WHERE available;
CREATE INDEX IF NOT EXISTS rr_product_categories ON rr_ai.product USING gin(categories);
CREATE INDEX IF NOT EXISTS rr_product_vector ON rr_ai.product USING hnsw(embedding vector_cosine_ops) WHERE embedding IS NOT NULL;
CREATE TABLE IF NOT EXISTS rr_ai.request_nonce(nonce text PRIMARY KEY,expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS rr_ai.request_quota(scope text NOT NULL,window_id bigint NOT NULL,used integer NOT NULL,expires_at timestamptz NOT NULL,PRIMARY KEY(scope,window_id));
CREATE INDEX IF NOT EXISTS rr_nonce_expiry ON rr_ai.request_nonce(expires_at);
CREATE INDEX IF NOT EXISTS rr_quota_expiry ON rr_ai.request_quota(expires_at);
-- Runtime read role needs SELECT on product only; quota role needs SELECT,INSERT,UPDATE on the two quota tables.
-- Sync role gets product writes only. Configure separate credentials explicitly before launch.
