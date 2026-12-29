-- Source-side searchable document and hash, independent of paid embeddings.
BEGIN;
ALTER TABLE catalog_products ADD COLUMN search_document text;
ALTER TABLE catalog_products ADD COLUMN content_hash text CHECK (content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$');
CREATE INDEX catalog_products_source_fts_idx ON catalog_products USING gin (to_tsvector('simple', search_document));
COMMIT;
