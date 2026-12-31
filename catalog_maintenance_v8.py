"""Server-side maintenance of the existing V8 catalogue used by V7.

Default: read-only preview. Explicit --apply updates the catalogue; explicit
--index-limit N additionally permits at most N *paid* embedding requests.
No customer/order data, no supplier fetch, no chat-server write privileges.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import time

from catalog_import_v8 import fetch_snapshot, write_snapshot
from rr_v7.store_profile import verify_database_identity
from embedding_windows.embedding_client_v8 import INDEX_MODEL, embed, normalize_api_key

INDEX_LOCK = 8331903  # session lock: direct PostgreSQL endpoint required
STALE = """p.product_status='publish' AND p.search_document IS NOT NULL
 AND p.content_hash IS NOT NULL AND NOT EXISTS (
 SELECT 1 FROM public.product_search s WHERE s.site_id=p.site_id
 AND s.embedding_model=%s AND s.content_hash=p.content_hash
 AND s.document=p.search_document AND s.embedding IS NOT NULL)"""
FETCH = """SELECT p.site_id,p.name,p.search_document,p.content_hash
 FROM public.catalog_products p WHERE """ + STALE + """ ORDER BY p.site_id LIMIT %s"""
WRITE = """INSERT INTO public.product_search(site_id,embedding_model,document,content_hash,embedding)
 SELECT p.site_id,%s,p.search_document,p.content_hash,%s::vector FROM public.catalog_products p
 WHERE p.site_id=%s AND p.product_status='publish' AND p.content_hash=%s AND p.search_document=%s
 ON CONFLICT(site_id,embedding_model) DO UPDATE SET
 document=EXCLUDED.document,content_hash=EXCLUDED.content_hash,embedding=EXCLUDED.embedding,updated_at=now()
 WHERE (product_search.content_hash,product_search.document) IS DISTINCT FROM (EXCLUDED.content_hash,EXCLUDED.document)
 OR product_search.embedding IS NULL"""


def plan_snapshot(items, existing):
    """Count catalogue and embedding changes, not just rows whose timestamps changed."""
    before = {str(row[0]): row[1:] for row in existing}
    result = dict(published=len(items), new=0, changed_content=0, commercial_only=0,
                  unchanged=0, missing=0)
    for p in items:
        old = before.pop(p['site_id'], None)
        if old is None:
            result['new'] += 1
        elif old[0] != p['content_hash']:
            result['changed_content'] += 1
        elif tuple(old[1:]) != (p['price'], p['available'], p['stock_quantity'], p['product_status']):
            result['commercial_only'] += 1
        else:
            result['unchanged'] += 1
    result['missing'] = sum(row[-1] == 'publish' for row in before.values())
    return result


def preview(conn, items):
    verify_database_identity(conn)
    with conn.cursor() as cur:
        cur.execute('SELECT site_id,content_hash,price,available,stock_quantity,product_status FROM public.catalog_products')
        return plan_snapshot(items, cur.fetchall())


def index_pending(conn, key, limit, rpm=60, *, sleep=time.sleep, clock=time.monotonic):
    """Never re-embed a current vector. One request per pending row, bounded
    by limit even if a concurrent catalogue update invalidates the result."""
    if type(limit) is not int or not 1 <= limit <= 100 or type(rpm) is not int or not 1 <= rpm <= 60:
        raise ValueError('invalid index budget')
    verify_database_identity(conn)
    with conn.cursor() as cur:
        cur.execute('SELECT pg_try_advisory_lock(%s)', (INDEX_LOCK,))
        if not cur.fetchone()[0]:
            return {'busy': True, 'attempted': 0, 'saved': 0}
    attempted = saved = 0
    try:
        with conn.cursor() as cur:
            cur.execute(FETCH, (INDEX_MODEL, limit))
            rows = cur.fetchall()
        for site_id, title, document, checksum in rows:
            if attempted >= limit:
                break
            # Validate source integrity before a paid request.
            if sha256(document.encode('utf-8')).hexdigest() != checksum:
                raise ValueError('catalog hash mismatch')
            start = clock()
            attempted += 1
            vector = embed(key, document, title=title)
            with conn.cursor() as cur:
                cur.execute(WRITE, (INDEX_MODEL, vector, site_id, checksum, document))
                saved += cur.rowcount
            if attempted < len(rows):
                sleep(max(0, 60/rpm - (clock()-start)))
    finally:
        with conn.cursor() as cur:
            cur.execute('SELECT pg_advisory_unlock(%s)', (INDEX_LOCK,))
    return {'busy': False, 'attempted': attempted, 'saved': saved}


def main():
    import httpx
    import psycopg
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--apply', action='store_true')
    p.add_argument('--index-limit', type=int, default=0)
    p.add_argument('--rpm', type=int, default=60)
    args = p.parse_args()
    if not 0 <= args.index_limit <= 100 or not 1 <= args.rpm <= 60 or (args.index_limit and not args.apply):
        p.error('indexing requires --apply, max 100 requests, max 60 rpm')
    started = datetime.now(timezone.utc)
    try:
        # Validate secrets before the write; never print a DSN or exception body.
        key = normalize_api_key(os.environ['RR_GEMINI_API_KEY']) if args.index_limit else None
        index_dsn = os.environ['RR_INDEX_DATABASE_URL'] if args.index_limit else None
        # Session lock cannot work reliably through transaction pooling.
        if index_dsn and '-pooler.' in index_dsn:
            raise ValueError('direct index endpoint required')
        auth = (os.environ['RR_WOO_CONSUMER_KEY'], os.environ['RR_WOO_CONSUMER_SECRET'])
        with httpx.Client(auth=auth, timeout=httpx.Timeout(40, connect=10),
                          follow_redirects=False, headers={'User-Agent':'RozumniRechiCatalogSync/1.0'}) as client:
            items = fetch_snapshot(client)
        with psycopg.connect(os.environ['RR_SYNC_DATABASE_URL'], connect_timeout=10, autocommit=True) as conn:
            print('Preview:', json.dumps(preview(conn, items)), flush=True)
            if args.apply:
                print('Catalogue updated rows:', write_snapshot(conn, items, started), flush=True)
        if args.index_limit:
            with psycopg.connect(index_dsn, connect_timeout=10, autocommit=True) as conn:
                print('Index:', json.dumps(index_pending(conn, key, args.index_limit, args.rpm)), flush=True)
    except Exception as exc:
        print('Maintenance stopped safely:', type(exc).__name__, flush=True)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
