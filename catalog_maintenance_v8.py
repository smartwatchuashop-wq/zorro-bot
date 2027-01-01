"""Server-side maintenance of the existing V8 catalogue used by V7.

Default: read-only preview. Explicit --apply updates the catalogue; explicit
--index-limit N additionally permits at most N *paid* embedding requests.
No customer/order data, no supplier fetch, no chat-server write privileges.
"""
import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import os
import re
import time
from urllib.parse import parse_qsl, unquote, urlsplit

from catalog_import_v8 import fetch_snapshot, write_snapshot
from catalog_commercial_v8 import commercial_preview, write_commercial
from rr_v7.store_profile import PROFILE, verify_database_identity
from embedding_windows.embedding_client_v8 import INDEX_MODEL, embed, normalize_api_key

MAINTENANCE_LOCK = 8331904  # covers fetch, transaction and index stage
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


def sku_group(sku, prefixes=None):
    """An operational grouping, not a verified supplier attribution."""
    configured = set(PROFILE.sku_prefixes if prefixes is None else prefixes)
    prefix, sep, suffix = str(sku or '').partition('-')
    return prefix.upper() if sep and suffix and prefix.upper() in configured else 'unassigned'


def plan_snapshot(items, existing, *, prefixes=None):
    """Count catalogue and embedding changes, not just rows whose timestamps changed."""
    before = {str(row[0]): row[1:] for row in existing}
    result = dict(published=len(items), new=0, changed_content=0, commercial_only=0,
                  unchanged=0, missing=0, sku_groups={})
    for p in items:
        group = result['sku_groups'].setdefault(sku_group(p.get('sku'), prefixes),
                    dict(published=0, available=0, new=0, changed_content=0, commercial_only=0, unchanged=0))
        group['published'] += 1
        group['available'] += int(p['available'])
        old = before.pop(p['site_id'], None)
        if old is None:
            result['new'] += 1
            group['new'] += 1
        elif old[0] != p['content_hash']:
            result['changed_content'] += 1
            group['changed_content'] += 1
        elif tuple(old[1:]) != (p['price'], p['available'], p['stock_quantity'], p['product_status']):
            result['commercial_only'] += 1
            group['commercial_only'] += 1
        else:
            result['unchanged'] += 1
            group['unchanged'] += 1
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


def database_target(dsn):
    """Accept only explicit direct, TLS-verified PostgreSQL URLs.

    Reject connection parameters that override the parsed endpoint. The two
    runtime roles must target the exact same database, not a separate branch.
    Do not log credentials or DSNs.
    """
    try:
        url = urlsplit(dsn)
        options = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
        params = dict(options)
        db = unquote(url.path[1:])
        if (url.scheme not in ('postgresql', 'postgres') or not url.hostname
                or not url.username or not url.password or not db
                or not re.fullmatch(r'[a-z0-9.-]+',url.hostname)
                or any(ord(c)<33 or ord(c)==127 for c in db)
                or '/' in db or url.fragment or ',' in url.netloc.split('@')[-1]
                or '-pooler.' in url.hostname or len(options) != len(params)
                or not set(params) <= {'sslmode', 'sslrootcert', 'channel_binding'}
                or params.get('sslmode') != 'verify-full'):
            raise ValueError('invalid maintenance database target')
        return (url.hostname, url.port or 5432, db)
    except (TypeError, ValueError, UnicodeError):
        raise ValueError('explicit direct TLS-verified maintenance database URL required') from None


@contextmanager
def maintenance_lock(conn):
    """A duplicate scheduled run exits before even fetching Woo pages."""
    with conn.cursor() as cur:
        cur.execute('SELECT pg_try_advisory_lock(%s)', (MAINTENANCE_LOCK,))
        acquired = cur.fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired:
            with conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_unlock(%s)', (MAINTENANCE_LOCK,))


def catalog_status(conn, index_conn):
    """Read only: no Woo/Gemini calls, no keys required for either service."""
    verify_database_identity(conn)
    verify_database_identity(index_conn)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*),count(*) FILTER (WHERE available) FROM public.catalog_products WHERE product_status='publish'")
        published, available = cur.fetchone()
        cur.execute("SELECT finished_at FROM public.catalog_sync_runs WHERE source_code IN ('woocommerce','woocommerce-commercial') AND status='success' ORDER BY started_at DESC LIMIT 1")
        last = cur.fetchone()
    with index_conn.cursor() as cur:
        cur.execute('SELECT count(*) FROM public.catalog_products p WHERE ' + STALE, (INDEX_MODEL,))
        pending = cur.fetchone()[0]
    return dict(published=published, available=available, pending=pending,
                last_success=last[0].isoformat() if last and last[0] else None)


def full_sync_due(conn, now, interval_hours=24):
    with conn.cursor() as cur:
        cur.execute("SELECT finished_at FROM public.catalog_sync_runs WHERE source_code='woocommerce' AND status='success' ORDER BY started_at DESC LIMIT 1")
        last=cur.fetchone()
    return not last or not last[0] or now-last[0]>=timedelta(hours=interval_hours)


def run_maintenance(conn, fetch, *, apply=False, index_conn=None, key=None, limit=0, rpm=60, commercial=False, auto_fetch=None):
    """Preflight both role connections, then serialize the entire write job."""
    if type(limit) is not int or not 0 <= limit <= 100 or type(rpm) is not int or not 1 <= rpm <= 60:
        raise ValueError('invalid maintenance budget')
    if commercial and auto_fetch is not None:
        raise ValueError('incompatible maintenance modes')
    if commercial and limit:
        raise ValueError('commercial refresh never calls the model')
    verify_database_identity(conn)
    if limit:
        if not apply or index_conn is None or not key:
            raise ValueError('index requires explicit write and index credentials')
        verify_database_identity(index_conn)
        # Check index read access before syncing; write errors are still
        # possible and are reported as a failed maintenance invocation.
        with index_conn.cursor() as cur:
            cur.execute(FETCH, (INDEX_MODEL, 1))
            cur.fetchall()
    def run():
        started = datetime.now(timezone.utc)
        commercial_run = commercial
        if auto_fetch is not None and not full_sync_due(conn,started):
            items = auto_fetch()
            report = commercial_preview(conn,items)
            if report['full_sync_required']:
                items = fetch()
            else:
                commercial_run = True
        else:
            items = fetch()
        result = {'mode': 'commercial' if commercial_run else 'full',
                  'preview': commercial_preview(conn, items) if commercial_run else preview(conn, items)}
        if apply:
            result['changed_rows'] = write_commercial(conn, items, started) if commercial_run else write_snapshot(conn, items, started)
        if limit:
            result['index'] = index_pending(index_conn, key, limit, rpm)
        return result
    if not apply:
        return run()
    with maintenance_lock(conn) as acquired:
        return run() if acquired else {'busy': True}


def main():
    import httpx
    import psycopg
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--status', action='store_true', help='Read DB status without supplier or model calls')
    strategy=p.add_mutually_exclusive_group()
    strategy.add_argument('--commercial-only', action='store_true', help='Fetch price/stock only; requires full sync when product identities change')
    strategy.add_argument('--auto', action='store_true', help='Commercial refresh normally, full if due (24 h) or product identity changes')
    p.add_argument('--index-limit', type=int, default=0)
    p.add_argument('--rpm', type=int, default=60)
    args = p.parse_args()
    if not 0 <= args.index_limit <= 100 or not 1 <= args.rpm <= 60 or (args.index_limit and not args.apply):
        p.error('indexing requires --apply, max 100 requests, max 60 rpm')
    if (args.commercial_only and (args.index_limit or args.status)) or (args.auto and args.status):
        p.error('commercial-only is incompatible with indexing or status')
    try:
        sync_dsn = os.environ['RR_SYNC_DATABASE_URL']
        target = database_target(sync_dsn)
        key = normalize_api_key(os.environ['RR_GEMINI_API_KEY']) if args.index_limit else None
        index_dsn = os.environ['RR_INDEX_DATABASE_URL'] if args.index_limit or args.status else None
        if index_dsn and database_target(index_dsn) != target:
            raise ValueError('sync and index must target same database')
        with ExitStack() as stack:
            conn = stack.enter_context(psycopg.connect(sync_dsn, connect_timeout=10, autocommit=True))
            index_conn = stack.enter_context(psycopg.connect(index_dsn, connect_timeout=10, autocommit=True)) if index_dsn else None
            if args.status:
                print('Status:', json.dumps(catalog_status(conn, index_conn)), flush=True)
                return
            auth = (os.environ['RR_WOO_CONSUMER_KEY'], os.environ['RR_WOO_CONSUMER_SECRET'])
            client = stack.enter_context(httpx.Client(auth=auth, timeout=httpx.Timeout(40, connect=10),
                          follow_redirects=False, headers={'User-Agent':'RRCatalogSync/1.0'}))
            result = run_maintenance(conn, lambda: fetch_snapshot(client, commercial=args.commercial_only), apply=args.apply,
                                     index_conn=index_conn, key=key, limit=args.index_limit, rpm=args.rpm, commercial=args.commercial_only,
                                     auto_fetch=(lambda: fetch_snapshot(client, commercial=True)) if args.auto else None)
            print('Maintenance:', json.dumps(result), flush=True)
    except Exception as exc:
        print('Maintenance stopped safely:', type(exc).__name__, flush=True)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
