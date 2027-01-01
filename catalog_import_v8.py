"""Read-only WooCommerce catalog snapshot -> new Rozumni Rechi Neon schema.
No customer/order reads; no WordPress writes; no embeddings or paid model calls.
Credentials are set out of band in environment variables. Preview is the default.
"""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import html
import json
import os
import re
from urllib.parse import urlsplit

from rr_v7.store_profile import PROFILE, verify_database_identity

ORIGIN = PROFILE.origin
MODEL_DIM = 768
COMMERCIAL_FIELDS = 'id,sku,type,status,catalog_visibility,price,stock_status,stock_quantity'
FIELDS = 'id,sku,name,type,status,catalog_visibility,price,stock_status,stock_quantity,manage_stock,permalink,categories,attributes,images,description,short_description,brands,date_modified_gmt'


def clean(value, limit=500):
    if value is None:
        return ''
    return ' '.join(html.unescape(re.sub(r'<[^>]*>', ' ', str(value))).split())[:limit]


def trusted_url(value):
    return PROFILE.safe_url(value) or None


def normalize_commercial(product):
    if type(product.get('id')) is not int or product['id'] <= 0:
        raise ValueError('invalid Woo product ID')
    if product.get('status') != 'publish':
        raise ValueError('expected published product')
    raw_price = product.get('price')
    price = None if raw_price in (None, '') else Decimal(str(raw_price))
    if price is not None and (not price.is_finite() or price < 0 or price >= 10**12 or price != price.quantize(Decimal('.01'))):
        raise ValueError('invalid UAH amount')
    stock = product.get('stock_quantity')
    if stock is not None and type(stock) is not int:
        raise ValueError('invalid stock quantity')
    stock = max(0, stock) if stock is not None else None
    kind = clean(product.get('type'), 40)
    visibility = product.get('catalog_visibility')
    if visibility not in ('visible','catalog','search','hidden'):
        raise ValueError('unexpected catalog visibility')
    stock_status = product.get('stock_status')
    if stock_status not in ('instock','outofstock','onbackorder'):
        raise ValueError('unexpected stock status')
    # Variations and external products need a dedicated purchase/availability adapter.
    available = (kind == 'simple' and visibility != 'hidden' and stock_status == 'instock'
                 and price is not None and price > 0 and (stock is None or stock > 0))
    sku = clean(product.get('sku'), 120) or None
    return dict(site_id=str(product['id']), sku=sku, product_type=kind,
                product_status='publish',price=price,available=available,stock_quantity=stock)


def normalize_product(product):
    commercial = normalize_commercial(product)
    name = clean(product.get('name'), 300)
    url = trusted_url(product.get('permalink'))
    if not name or not url:
        raise ValueError('missing name or trusted product URL')
    price, available, stock, kind = (commercial[k] for k in ('price','available','stock_quantity','product_type'))
    categories = list(dict.fromkeys(clean(c.get('name'), 150) for c in product.get('categories', []) if clean(c.get('name'))))
    attributes = {}
    for a in product.get('attributes', [])[:100]:
        key = clean(a.get('name'), 120)
        values = sorted({clean(v, 150) for v in a.get('options', [])[:50] if clean(v)})
        if key and values:
            attributes[key] = ', '.join(values)[:1200]
    brands = [clean(b.get('name'), 120) for b in product.get('brands', []) if clean(b.get('name'))]
    brand = ', '.join(brands)[:300] or next((v for k,v in attributes.items() if k.casefold() in ('бренд','виробник','brand','manufacturer')), '')
    description = clean(product.get('description') or product.get('short_description'), 3000)
    sku = clean(product.get('sku'), 120) or None
    source_modified = product.get('date_modified_gmt')
    modified = datetime.fromisoformat(source_modified.replace('Z','+00:00')).replace(tzinfo=timezone.utc) if source_modified else None
    # Stable document contains no volatile commercial or image/link fields.
    doc = json.dumps(dict(name=name,sku=sku,vendor=brand,categories=sorted(categories),attributes=attributes,description=description),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    # Hash exact text used by the indexer, not the unbounded raw description.
    doc = doc[:5500]
    return dict(site_id=str(product['id']),sku=sku,name=name,vendor=brand,category=categories[0] if categories else '',categories=sorted(categories),description=description,attributes=attributes,price=price,currency='UAH',available=available,stock_quantity=stock,product_status='publish',product_type=kind,url=url,image=next((u for i in product.get('images',[]) if (u:=trusted_url(i.get('src')))),None),source_modified_at=modified,search_document=doc,content_hash=hashlib.sha256(doc.encode()).hexdigest())


def fetch_snapshot(client, max_pages=300, per_page=100, *, commercial=False):
    items, skus, expected = {}, set(), None
    for page in range(1, max_pages+1):
        reply=client.get(ORIGIN+'/wp-json/wc/v3/products',params={'per_page':per_page,'page':page,'status':'publish','orderby':'id','order':'asc','_fields':COMMERCIAL_FIELDS if commercial else FIELDS})
        reply.raise_for_status()
        raw=reply.json()
        if not isinstance(raw,list):
            raise ValueError('not a Woo catalog page')
        total,pages=int(reply.headers['X-WP-Total']),int(reply.headers['X-WP-TotalPages'])
        if total <= 0 or pages != (total+per_page-1)//per_page or pages > max_pages:
            raise ValueError('unexpected Woo pagination')
        if expected is None: expected=(total,pages)
        if expected!=(total,pages) or len(raw)!=min(per_page,total-(page-1)*per_page):
            raise ValueError('incomplete or changed Woo catalog')
        for product in raw:
            row=normalize_commercial(product) if commercial else normalize_product(product)
            if row['site_id'] in items or (row['sku'] and row['sku'].casefold() in skus):
                raise ValueError('duplicate Woo ID or SKU')
            items[row['site_id']]=row
            if row['sku']: skus.add(row['sku'].casefold())
        if page==pages: break
    if expected is None or len(items)!=expected[0]:
        raise ValueError('incomplete catalog snapshot')
    return list(items.values())


COLUMNS=('site_id','sku','name','vendor','category','categories','description','attributes','price','currency','available','stock_quantity','product_status','product_type','url','image','source_modified_at','search_document','content_hash')
MUTABLE=COLUMNS[1:]
UPSERT='INSERT INTO catalog_products ('+', '.join(COLUMNS)+') VALUES ('+', '.join('%s' for _ in COLUMNS)+') ON CONFLICT (site_id) DO UPDATE SET '+', '.join(f'{c}=EXCLUDED.{c}' for c in MUTABLE)+', last_seen_at=now(), updated_at=now() WHERE ('+', '.join('catalog_products.'+c for c in MUTABLE)+') IS DISTINCT FROM ('+', '.join('EXCLUDED.'+c for c in MUTABLE)+')'


def guard_snapshot(items, previous, started_at, old_run=None):
    """Fail closed on unusual mass removal or document format drift.
    New supplier products may be added without invalidating existing vectors.
    A deliberate bulk rewrite needs a reviewed migration, not an unattended job.
    """
    if not items:
        raise ValueError('empty snapshot')
    old = dict(previous)
    current = {p['site_id']:p['content_hash'] for p in items}
    baseline = max(len(old), old_run[0] if old_run else 0)
    if (old_run and started_at <= old_run[1]) or (baseline and len(items) < baseline*.75):
        raise ValueError('older or unexpectedly small snapshot; manual review')
    missing = old.keys() - current.keys()
    changed = sum(old[k] != current[k] for k in old.keys() & current.keys())
    if len(old) >= 50 and (len(missing) > len(old)*.25 or changed > len(old)*.20):
        raise ValueError('unusual mass deletion or content change; manual review')


def write_snapshot(conn,items,started_at):
    from psycopg.types.json import Jsonb
    if not items: raise ValueError('empty snapshot')
    with conn.transaction():
        verify_database_identity(conn)
        with conn.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(8331902)')
            cur.execute("SELECT products_seen,started_at FROM catalog_sync_runs WHERE source_code IN ('woocommerce','woocommerce-commercial') AND status='success' ORDER BY started_at DESC LIMIT 1")
            old=cur.fetchone()
            # Initial imports may predate the run log. Protect the existing
            # published catalogue even on the first automated sync.
            # Reject an accidentally reused database belonging to another shop.
            cur.execute("SELECT DISTINCT url FROM catalog_products WHERE url IS NOT NULL AND url<>''")
            if any(not PROFILE.safe_url(row[0]) for row in cur.fetchall()):
                raise ValueError('catalog belongs to another shop; stop')
            cur.execute("SELECT site_id,content_hash FROM catalog_products WHERE product_status='publish'")
            guard_snapshot(items,cur.fetchall(),started_at,old)
            changed=0
            for item in items:
                cur.execute(UPSERT,[Jsonb(item[c]) if c=='attributes' else item[c] for c in COLUMNS])
                changed+=cur.rowcount
            ids=[item['site_id'] for item in items]
            cur.execute('UPDATE catalog_products SET last_seen_at=now() WHERE site_id=ANY(%s)',(ids,))
            # Complete published catalog read: leave missing items stored, but never recommend them.
            cur.execute("UPDATE catalog_products SET available=false,product_status='missing',updated_at=now() WHERE product_status='publish' AND NOT(site_id=ANY(%s))",(ids,))
            changed+=cur.rowcount
            cur.execute("INSERT INTO catalog_sync_runs(source_code,status,started_at,finished_at,products_seen,products_changed) VALUES('woocommerce','success',%s,now(),%s,%s)",(started_at,len(items),changed))
    return changed


def main():
    import httpx
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true',help='Write a validated full snapshot into the dedicated consultant database')
    args=parser.parse_args()
    started=datetime.now(timezone.utc)
    # Never use query-string auth or disable TLS. A read-only key is required.
    key,secret=os.environ['RR_WOO_CONSUMER_KEY'],os.environ['RR_WOO_CONSUMER_SECRET']
    try:
        with httpx.Client(auth=(key,secret),timeout=httpx.Timeout(40,connect=10),follow_redirects=False,headers={'User-Agent':'RozumniRechiCatalogSync/1.0'}) as client:
            items=fetch_snapshot(client)
        print('Validated:',len(items),'eligible:',sum(x['available'] for x in items),'without embeddings yet')
        if args.apply:
            import psycopg
            with psycopg.connect(os.environ['RR_SYNC_DATABASE_URL'],connect_timeout=10) as conn:
                print('Changed:',write_snapshot(conn,items,started))
    except Exception as exc:
        # Do not print exception text (may include an authenticated URL or DSN).
        print('Import stopped safely:',type(exc).__name__)
        raise SystemExit(1) from None

if __name__=='__main__': main()
