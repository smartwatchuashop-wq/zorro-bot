"""Explicit catalog import + incremental embeddings. Never called from a chat request."""
import argparse
import os
import httpx
from .catalog import normalize, ORIGIN
from .model import embedding


def fetch_all():
    items={}; expected=None
    with httpx.Client(timeout=25,follow_redirects=False) as client:
        for page in range(1,1001):
            resp=client.get(ORIGIN+'/wp-json/wc/store/v1/products',params={'per_page':100,'page':page,'orderby':'id','order':'asc'});resp.raise_for_status()
            raw=resp.json()
            if not isinstance(raw,list):raise RuntimeError('unexpected Woo response')
            count=int(resp.headers['X-WP-Total']); pages=int(resp.headers['X-WP-TotalPages'])
            if expected is None:expected=(count,pages)
            if expected!=(count,pages):raise RuntimeError('catalog changed during import; retry')
            for p in raw:
                item=normalize(p)
                if item['site_id'] in items:raise RuntimeError('duplicate id; retry')
                items[item['site_id']]=item
            if page>=pages:break
        else:raise RuntimeError('page limit exceeded')
    if not expected or len(items)!=expected[0] or not items:raise RuntimeError('incomplete or empty catalog; no writes')
    return list(items.values())


def sync(conn,items):
    from psycopg.types.json import Jsonb
    with conn.transaction():
        with conn.cursor() as c:
            # Prevent sync and index runs racing; no destructive deletes.
            c.execute('SELECT pg_advisory_xact_lock(8331901)')
            c.execute('SELECT count(*) FROM rr_ai.product WHERE available'); old=c.fetchone()[0]
            if old>50 and len(items)<old*.75:raise RuntimeError('large catalog reduction; manual review required')
            for p in items:
                row={**p,'attributes':Jsonb(p['attributes'])}
                c.execute('''INSERT INTO rr_ai.product(site_id,sku,name,categories,attributes,description,price,currency,available,url,image,document,content_hash)
                    VALUES (%(site_id)s,%(sku)s,%(name)s,%(categories)s,%(attributes)s,%(description)s,%(price)s,%(currency)s,%(available)s,%(url)s,%(image)s,%(document)s,%(content_hash)s)
                    ON CONFLICT(site_id) DO UPDATE SET sku=excluded.sku,name=excluded.name,categories=excluded.categories,attributes=excluded.attributes,
                    description=excluded.description,price=excluded.price,currency=excluded.currency,available=excluded.available,url=excluded.url,image=excluded.image,
                    document=excluded.document,content_hash=excluded.content_hash,synced_at=now()''',row)
            c.execute('UPDATE rr_ai.product SET available=false WHERE NOT(site_id=ANY(%s)) AND available',([p['site_id'] for p in items],))
    return len(items)


def index(conn,limit):
    from .model import config
    model=config('EMBEDDING_MODEL')
    with conn.cursor() as c:
        c.execute('SELECT site_id,document,content_hash FROM rr_ai.product WHERE available AND (embedding IS NULL OR embedding_hash IS DISTINCT FROM content_hash OR embedding_model IS DISTINCT FROM %s) ORDER BY site_id LIMIT %s',(model,limit)); rows=c.fetchall()
    conn.commit()
    updated=0
    for pid,doc,checksum in rows:
        v,version=embedding(doc,query=False)
        with conn.transaction():
            with conn.cursor() as c:
                c.execute('UPDATE rr_ai.product SET embedding=%s::vector,embedding_hash=%s,embedding_model=%s WHERE site_id=%s AND content_hash=%s AND available',(v,checksum,version,pid,checksum));updated+=c.rowcount
    return updated


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['preview','sync','index','cleanup']);parser.add_argument('--limit',type=int,default=20);args=parser.parse_args()
    if args.action=='preview':print('Validated Woo products:',len(fetch_all()));raise SystemExit(0)
    import psycopg
    dsn=os.environ['RR_QUOTA_DATABASE_URL' if args.action=='cleanup' else 'RR_SYNC_DATABASE_URL']
    with psycopg.connect(dsn,connect_timeout=10) as conn:
        if args.action=='sync':print('Synced:',sync(conn,fetch_all()))
        elif args.action=='index':
            if not 1<=args.limit<=1000:raise ValueError('invalid limit')
            print('Indexed:',index(conn,args.limit))
        else:
            with conn.cursor() as cur:
                cur.execute('DELETE FROM rr_ai.request_nonce WHERE expires_at<now()');cur.execute('DELETE FROM rr_ai.request_quota WHERE expires_at<now()')
            print('Expired quota records removed')
