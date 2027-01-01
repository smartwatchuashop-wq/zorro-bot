"""Fast price/stock-only refresh, based on a complete WooCommerce snapshot.
No embedding or product metadata writes. A catalogue identity change requires
an explicit full synchronization, never an inferred partial replacement.
"""
from rr_v7.store_profile import PROFILE, verify_database_identity

READ = "SELECT site_id,sku,product_type,price,available,stock_quantity,url FROM public.catalog_products WHERE product_status='publish'"
UPDATE = """UPDATE public.catalog_products SET price=%s,available=%s,stock_quantity=%s,updated_at=now()
 WHERE site_id=%s AND product_status='publish' AND sku IS NOT DISTINCT FROM %s
 AND product_type=%s AND (price,available,stock_quantity) IS DISTINCT FROM (%s,%s,%s)"""


def plan_commercial(items, existing):
    if not items:
        raise ValueError('empty commercial snapshot')
    previous={str(r[0]):r[1:] for r in existing}
    current={r['site_id']:r for r in items}
    if len(current)!=len(items):
        raise ValueError('duplicate product ID')
    if any(not PROFILE.safe_url(r[-1]) for r in previous.values()):
        raise ValueError('foreign or missing catalogue URL')
    new=current.keys()-previous.keys()
    missing=previous.keys()-current.keys()
    identity=sum((current[k]['sku'],current[k]['product_type'])!=tuple(previous[k][:2]) for k in current.keys()&previous.keys())
    if new or missing or identity:
        return dict(published=len(items),new=len(new),missing=len(missing),identity_changes=identity,
                    full_sync_required=True,changed=None),[]
    changed=[p for k,p in current.items() if (p['price'],p['available'],p['stock_quantity'])!=tuple(previous[k][2:5])]
    return dict(published=len(items),new=0,missing=0,identity_changes=0,full_sync_required=False,
                changed=len(changed),available=sum(p['available'] for p in items)),changed


def commercial_preview(conn, items):
    verify_database_identity(conn)
    with conn.cursor() as cur:
        cur.execute(READ)
        return plan_commercial(items,cur.fetchall())[0]


def write_commercial(conn,items,started_at):
    """Only three sellability fields and updated_at may change."""
    with conn.transaction():
        verify_database_identity(conn)
        with conn.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(8331902)')
            cur.execute("SELECT started_at FROM public.catalog_sync_runs WHERE source_code IN ('woocommerce','woocommerce-commercial') AND status='success' ORDER BY started_at DESC LIMIT 1")
            last=cur.fetchone()
            if last and started_at<=last[0]:
                raise ValueError('stale commercial snapshot')
            cur.execute(READ)
            report,changed=plan_commercial(items,cur.fetchall())
            if report['full_sync_required']:
                raise ValueError('full sync required; no commercial writes')
            for p in changed:
                values=(p['price'],p['available'],p['stock_quantity'])
                cur.execute(UPDATE,(*values,p['site_id'],p['sku'],p['product_type'],*values))
                if cur.rowcount!=1:
                    raise ValueError('catalogue changed during refresh')
            cur.execute("INSERT INTO public.catalog_sync_runs(source_code,status,started_at,finished_at,products_seen,products_changed) VALUES('woocommerce-commercial','success',%s,now(),%s,%s)", (started_at,len(items),len(changed)))
            return len(changed)
