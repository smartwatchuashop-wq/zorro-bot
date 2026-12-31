-- Apply only on a dedicated staging branch first; does not touch catalog/vector tables.
CREATE SCHEMA IF NOT EXISTS rr_ai;
CREATE TABLE IF NOT EXISTS rr_ai.request_nonce (
    nonce text PRIMARY KEY, expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS rr_ai.request_quota (
    scope text NOT NULL, window_id bigint NOT NULL, used integer NOT NULL,
    expires_at timestamptz NOT NULL, PRIMARY KEY(scope,window_id)
);
CREATE INDEX IF NOT EXISTS rr_nonce_expiry ON rr_ai.request_nonce(expires_at);
CREATE INDEX IF NOT EXISTS rr_quota_expiry ON rr_ai.request_quota(expires_at);
-- Dedicated role limited to these two tables; cleanup scheduled separately.
