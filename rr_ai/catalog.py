"""WooCommerce normalization and retrieval. Catalog data is untrusted text, never instructions."""
from decimal import Decimal, InvalidOperation
import hashlib
import html
import json
import re
from urllib.parse import urlsplit

HOST = 'rozumni-rechi.com.ua'
ORIGIN = 'https://' + HOST


def clean(value, limit=200):
    return ' '.join(html.unescape(re.sub(r'<[^>]*>', ' ', str(value or ''))).split())[:limit]


def safe_url(value):
    try:
        u = urlsplit(str(value or ''))
        if (u.scheme == 'https' and u.hostname == HOST and u.port in (None,443)
                and not u.username and not u.password and not any(ord(c)<33 for c in str(value))):
            return str(value)
    except ValueError:
        pass
    return ''


def normalize(p):
    if type(p.get('id')) is not int or p['id'] <= 0:
        raise ValueError('invalid product id')
    prices = p['prices']
    if prices.get('currency_code') != 'UAH' or prices.get('currency_minor_unit') != 2:
        raise ValueError('unsupported currency')
    price = Decimal(str(prices['price'])) / 100
    if not price.is_finite() or price < 0 or price >= Decimal('1000000000'):
        raise ValueError('invalid price')
    url = safe_url(p.get('permalink'))
    if not url or not clean(p.get('name')):
        raise ValueError('missing product name or trusted URL')
    categories = sorted({clean(x.get('name'),100) for x in p.get('categories',[]) if x.get('name')})
    attributes = {}
    for a in p.get('attributes',[])[:60]:
        name = clean(a.get('name'),100)
        value = ', '.join(clean(t.get('name'),150) for t in a.get('terms',[])[:20] if t.get('name'))[:500]
        if name and value:
            attributes[name] = value
    item = dict(site_id=p['id'], sku=clean(p.get('sku'),80), name=clean(p['name'],200),
                categories=categories, attributes=attributes, description=clean(p.get('description'),1800),
                price=price, currency='UAH', available=(p.get('is_in_stock') is True and price > 0), url=url,
                image=next((v for a in p.get('images',[]) if (v:=safe_url(a.get('src')))), ''))
    # Price, stock, image, URL deliberately excluded: no re-embedding for live commercial changes.
    doc = json.dumps({k:item[k] for k in ('name','sku','categories','attributes','description')},ensure_ascii=False,sort_keys=True)
    item['document'] = doc[:5500]
    item['content_hash'] = hashlib.sha256(item['document'].encode()).hexdigest()
    return item


def fuse(branches, limit=24):
    scores={}
    for weight, ids in branches:
        for rank, pid in enumerate(dict.fromkeys(ids),1):
            scores[pid]=scores.get(pid,0)+weight/(60+rank)
    return sorted(scores,key=lambda k:(-scores[k],k))[:limit]


def search(conn, query, vector=None, max_price=None, category=None, model=None):
    """Fixed SQL, bounded results, FTS/trigram independent of index completeness."""
    from psycopg.rows import dict_row
    where="available AND price>0"
    args=[]
    if max_price is not None:
        where+=' AND price<=%s';args.append(max_price)
    if category:
        where+=' AND %s=ANY(categories)';args.append(category)
    branches=[]
    with conn.cursor(row_factory=dict_row) as c:
        c.execute(f'SELECT site_id FROM rr_ai.product WHERE {where} AND lower(sku)=lower(%s) LIMIT 20',args+[query]);branches.append((5,[r['site_id'] for r in c.fetchall()]))
        c.execute(f"SELECT site_id FROM rr_ai.product WHERE {where} AND to_tsvector('simple',document) @@ plainto_tsquery('simple',%s) ORDER BY ts_rank_cd(to_tsvector('simple',document),plainto_tsquery('simple',%s)) DESC LIMIT 60",args+[query,query]);branches.append((1.2,[r['site_id'] for r in c.fetchall()]))
        c.execute(f'SELECT site_id FROM rr_ai.product WHERE {where} AND name %% %s ORDER BY similarity(name,%s) DESC LIMIT 60',args+[query,query]);branches.append((1,[r['site_id'] for r in c.fetchall()]))
        if vector is not None and model:
            c.execute(f'SELECT site_id FROM rr_ai.product WHERE {where} AND embedding IS NOT NULL AND embedding_hash=content_hash AND embedding_model=%s ORDER BY embedding <=> %s::vector LIMIT 80',args+[model,vector]);branches.append((1.3,[r['site_id'] for r in c.fetchall()]))
        ids=fuse(branches)
        if not ids:return []
        c.execute(f'SELECT site_id,sku,name,categories,attributes,price,url,image FROM rr_ai.product WHERE {where} AND site_id=ANY(%s)',args+[ids]);rows={r['site_id']:r for r in c.fetchall()}
    return [rows[i] for i in ids if i in rows]
