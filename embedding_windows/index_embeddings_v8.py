"""Index the dedicated Rozumni Rechi Neon project. No WooCommerce/customer access."""
import argparse
import getpass
import hashlib
import os
import re
import secrets
import sys
import time
from urllib.parse import urlsplit

from embedding_client_v8 import INDEX_MODEL, embed, EmbeddingError

HOST = "ep-cool-credit-bgzt7cqc.c-9.eu-central-1.aws.neon.tech"
DBNAME = "consultant"
SERVICE = "Rozumni Rechi AI Embeddings V8"
ROLE_PREFIX = "rr_indexer_"
STALE = """p.product_status='publish' AND p.search_document IS NOT NULL
 AND p.content_hash IS NOT NULL AND NOT EXISTS (
 SELECT 1 FROM public.product_search s WHERE s.site_id=p.site_id
 AND s.embedding_model=%s AND s.content_hash=p.content_hash)"""
STATUS = """SELECT count(*) FILTER (WHERE p.product_status='publish'),
 count(*) FILTER (WHERE p.product_status='publish' AND p.available),
 count(*) FILTER (WHERE """ + STALE + """) FROM public.catalog_products p"""
FETCH = """SELECT p.site_id,p.name,p.search_document,p.content_hash
 FROM public.catalog_products p WHERE """ + STALE + """ ORDER BY p.site_id LIMIT %s"""
WRITE = """INSERT INTO public.product_search(site_id,embedding_model,document,content_hash,embedding)
 SELECT p.site_id,%s,p.search_document,p.content_hash,%s::vector FROM public.catalog_products p
 WHERE p.site_id=%s AND p.product_status='publish' AND p.content_hash=%s
 AND p.search_document=%s
 ON CONFLICT(site_id,embedding_model) DO UPDATE SET
 document=EXCLUDED.document,content_hash=EXCLUDED.content_hash,embedding=EXCLUDED.embedding,updated_at=now()
 WHERE product_search.content_hash IS DISTINCT FROM EXCLUDED.content_hash"""

def check_dsn(dsn, owner=False):
    u = urlsplit(dsn)
    if (u.scheme not in ("postgresql","postgres") or u.hostname != HOST or u.path != "/" + DBNAME
            or u.port not in (None,5432) or not u.password or u.fragment):
        raise ValueError("Wrong Neon project. In Connect, turn off Connection pooling.")
    if owner and u.username != "consultant_owner":
        raise ValueError("Setup needs consultant_owner")
    if not owner and not re.fullmatch(ROLE_PREFIX + r"[a-f0-9]{12}", u.username or ""):
        raise ValueError("Use the dedicated indexer account")
    return u

def connect(dsn, owner=False):
    import psycopg
    from urllib.parse import unquote
    u=check_dsn(dsn,owner)
    # Reconstruct fixed settings, ignoring URL query parameters (e.g. sslmode).
    return psycopg.connect(host=HOST,port=5432,dbname=DBNAME,user=unquote(u.username),
        password=unquote(u.password),sslmode="verify-full",sslrootcert="system",
        connect_timeout=15,autocommit=True,application_name="rr_embeddings_v8")

def vault():
    if os.name != "nt":
        raise RuntimeError("Windows Credential Manager is required")
    from keyring.backends.Windows import WinVaultKeyring
    return WinVaultKeyring()

def setup():
    from psycopg import sql
    from urllib.parse import quote
    v=vault()
    if v.get_password(SERVICE,"neon"):
        print("Already configured. Choose Status or Index."); return
    print("Open Neon -> rozumni-rechi-ai -> Connect, database consultant, consultant_owner.")
    print("Turn OFF connection pooling. Copy the connection URL. It is not sent to this chat.")
    owner=getpass.getpass("Neon owner connection URL (hidden): ").strip()
    check_dsn(owner,owner=True)
    key=getpass.getpass("Gemini API key (hidden): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,150}",key):
        raise ValueError("Invalid API key format")
    # If vault is unavailable, fail before creating a database account.
    v.set_password(SERVICE,"gemini",key)
    role=ROLE_PREFIX+secrets.token_hex(6)
    pw=secrets.token_urlsafe(36)
    dsn=f"postgresql://{role}:{quote(pw,safe='')}@{HOST}/{DBNAME}"
    with connect(owner,owner=True) as conn:
        with conn.transaction(), conn.cursor() as c:
            c.execute("SELECT to_regclass('public.catalog_products'),to_regclass('public.product_search')")
            if not all(c.fetchone()): raise RuntimeError("Unexpected schema")
            ident=sql.Identifier(role)
            c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION").format(ident,sql.Literal(pw)))
            for grant in [
                "GRANT CONNECT ON DATABASE consultant TO {}",
                "GRANT USAGE ON SCHEMA public TO {}",
                "GRANT SELECT (site_id,name,product_status,available,search_document,content_hash) ON public.catalog_products TO {}",
                "GRANT SELECT (site_id,embedding_model,content_hash,document,embedding,updated_at) ON public.product_search TO {}",
                "GRANT INSERT (site_id,embedding_model,document,content_hash,embedding) ON public.product_search TO {}",
                "GRANT UPDATE (document,content_hash,embedding,updated_at) ON public.product_search TO {}",
            ]:
                c.execute(sql.SQL(grant).format(ident))
            # This role has no explicitly granted memberships.
        # Test restricted role before saving; owner credential never stored.
        with connect(dsn) as restricted:
            with restricted.cursor() as c:
                c.execute(STATUS,(INDEX_MODEL,)); print("Catalog / available / remaining:",c.fetchone())
        v.set_password(SERVICE,"neon",dsn)
    print("Setup complete. Owner password was not saved. Restricted role:",role)

def digest(doc):
    return hashlib.sha256(doc.encode("utf-8")).hexdigest()

def run(conn, api_key, limit, rpm):
    done=0; attempted=0
    while attempted<limit:
        with conn.cursor() as c:
            c.execute(FETCH,(INDEX_MODEL,min(20,limit-attempted)));rows=c.fetchall()
        if not rows:break
        for site_id,title,document,checksum in rows:
            if digest(document)!=checksum:
                raise ValueError("Catalog hash mismatch; stop without embedding")
            started=time.monotonic()
            vector=embed(api_key,document,title=title)
            attempted+=1
            # Hash and document guard: if a sync changes content before insertion,
            # do not store a vector for the old version as if it were current.
            with conn.cursor() as c:
                c.execute(WRITE,(INDEX_MODEL,vector,site_id,checksum,document))
                done+=c.rowcount
            print(f"Processed {attempted}/{limit}; saved {done}",flush=True)
            if attempted<limit:
                time.sleep(max(0,60/rpm-(time.monotonic()-started)))
    return done

def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["setup","status","test","index"])
    p.add_argument("--limit",type=int,default=200,help="Max API requests per index run, 1-5000")
    p.add_argument("--rpm",type=int,default=12,help="Maximum requests/minute, 1-60")
    a=p.parse_args(argv)
    if not 1<=a.limit<=5000 or not 1<=a.rpm<=60:
        p.error("Invalid limit or rpm")
    if a.action=="setup":setup();return
    v=vault()
    dsn=v.get_password(SERVICE,"neon")
    if not dsn:raise RuntimeError("Run Setup first")
    with connect(dsn) as conn:
        with conn.cursor() as c:
            c.execute(STATUS,(INDEX_MODEL,));total,available,remaining=c.fetchone()
        print(f"Published: {total}; available: {available}; valid index: {total-remaining}; pending: {remaining}")
        if a.action=="status" or not remaining:return
        limit=min(5 if a.action=="test" else a.limit,remaining)
        print(f"Up to {limit} model requests; may be billed under your Gemini plan.")
        if input("Type YES to proceed: ").strip()!="YES":print("Cancelled");return
        key=v.get_password(SERVICE,"gemini")
        if not key:raise RuntimeError("Gemini credential missing")
        print("New vectors saved:",run(conn,key,limit,a.rpm))
        with conn.cursor() as c:
            c.execute(STATUS,(INDEX_MODEL,));print("Catalog / available / pending:",c.fetchone())

if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:
        print("\nStopped. Previously saved vectors will be reused.");sys.exit(130)
    except EmbeddingError as e:
        print(str(e)+". Already committed vectors are safe. Check quota/key and rerun.");sys.exit(1)
    except Exception as e:
        print("Stopped safely:",type(e).__name__,". Check configuration. No credentials printed.")
        sys.exit(1)
