-- Initial schema of the Rozumni Rechi AI consultant (PostgreSQL 17).
-- WooCommerce is authoritative for retail prices, availability, and public URLs.
-- Supplier offers are isolated by supplier + supplier SKU. No customer data is stored.
-- Embeddings retain the V7 768-dimensional format; price/stock updates do not re-embed descriptions.
-- Run once on a new database inside a transaction.
BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE catalog_suppliers (
    supplier_code text PRIMARY KEY CHECK (supplier_code ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
    display_name text NOT NULL CHECK (length(trim(display_name)) > 0),
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE catalog_products (
    site_id text PRIMARY KEY CHECK (length(trim(site_id)) > 0),
    sku text UNIQUE CHECK (sku IS NULL OR length(trim(sku)) > 0),
    name text NOT NULL CHECK (length(trim(name)) > 0),
    vendor text NOT NULL DEFAULT '',
    category text NOT NULL DEFAULT '',
    categories text[] NOT NULL DEFAULT '{}',
    description text NOT NULL DEFAULT '',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(attributes) = 'object'),
    price numeric(14,2) CHECK (price >= 0),
    currency char(3) NOT NULL DEFAULT 'UAH' CHECK (currency ~ '^[A-Z]{3}$'),
    available boolean NOT NULL DEFAULT false,
    stock_quantity integer CHECK (stock_quantity >= 0),
    product_status text NOT NULL DEFAULT 'draft',
    product_type text NOT NULL DEFAULT 'simple',
    url text,
    image text,
    source_modified_at timestamptz,
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (NOT available OR (price IS NOT NULL AND price > 0 AND url IS NOT NULL AND length(trim(url)) > 0))
);

CREATE TABLE supplier_offers (
    supplier_code text NOT NULL REFERENCES catalog_suppliers(supplier_code),
    supplier_sku text NOT NULL CHECK (length(trim(supplier_sku)) > 0),
    site_id text REFERENCES catalog_products(site_id),
    supplier_price numeric(14,2) CHECK (supplier_price >= 0),
    currency char(3) NOT NULL DEFAULT 'UAH' CHECK (currency ~ '^[A-Z]{3}$'),
    stock_quantity integer CHECK (stock_quantity >= 0),
    available boolean NOT NULL DEFAULT false,
    source_updated_at timestamptz,
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (supplier_code, supplier_sku)
);

CREATE TABLE product_search (
    site_id text NOT NULL REFERENCES catalog_products(site_id) ON DELETE CASCADE,
    embedding_model text NOT NULL CHECK (length(trim(embedding_model)) > 0),
    document text NOT NULL CHECK (length(trim(document)) > 0),
    content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    embedding vector(768) NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, embedding_model)
);

CREATE TABLE catalog_sync_runs (
    run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_code text NOT NULL,
    status text NOT NULL CHECK (status IN ('running','success','partial','failed')),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    products_seen integer NOT NULL DEFAULT 0 CHECK (products_seen >= 0),
    products_changed integer NOT NULL DEFAULT 0 CHECK (products_changed >= 0),
    error_code text,
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);

CREATE INDEX catalog_products_available_price_idx ON catalog_products (category, price) WHERE available AND product_status = 'publish';

CREATE INDEX catalog_products_categories_idx ON catalog_products USING gin (categories);

CREATE INDEX catalog_products_name_trgm_idx ON catalog_products USING gin (lower(name) gin_trgm_ops);

CREATE INDEX catalog_products_sku_trgm_idx ON catalog_products USING gin (lower(sku) gin_trgm_ops);

CREATE INDEX catalog_products_vendor_trgm_idx ON catalog_products USING gin (lower(vendor) gin_trgm_ops);

CREATE INDEX supplier_offers_site_idx ON supplier_offers (site_id);

CREATE INDEX product_search_document_fts_idx ON product_search USING gin (to_tsvector('simple', document));

CREATE INDEX product_search_embedding_hnsw_idx ON product_search USING hnsw (embedding vector_cosine_ops);

CREATE INDEX catalog_sync_runs_source_time_idx ON catalog_sync_runs (source_code, started_at DESC);

INSERT INTO catalog_suppliers (supplier_code, display_name) VALUES ('best-time', 'Best Time');

COMMIT;
