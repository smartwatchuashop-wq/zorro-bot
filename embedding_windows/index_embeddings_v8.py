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

from embedding_client_v8 import INDEX_MODEL, embed, EmbeddingError, normalize_api_key, verify_api_key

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

def normalize_owner(dsn):
    # Accept the ordinary copied Neon URL or the psql snippet without running it.
    dsn=dsn.strip()
    m=re.fullmatch(r"psql\s+(['\"])(postgres(?:ql)?://[^\r\n]+)\1",dsn)
    if m: dsn=m.group(2)
    elif dsn[:1] in ("'",'"') and dsn[-1:]==dsn[:1]: dsn=dsn[1:-1]
    return dsn

class SetupInputError(ValueError):
    """Only fixed, safe instructions; never include the submitted credential."""

def check_dsn(dsn, owner=False):
    if owner: dsn=normalize_owner(dsn)
    try:
        u=urlsplit(dsn)
        port=u.port
        host=u.hostname
    except ValueError:
        raise SetupInputError("Неправильний формат адреси Neon. Натисніть Copy snippet.") from None
    # A pooled URL for this exact endpoint can safely use the direct host:
    # the credentials/database are identical, and connect() always uses HOST.
    pool_host=HOST.replace("ep-cool-credit-bgzt7cqc.","ep-cool-credit-bgzt7cqc-pooler.",1)
    if not dsn:
        raise SetupInputError("Адреса порожня. Спочатку скопіюйте її у Neon.")
    if host not in ({HOST,pool_host} if owner else {HOST}) or u.path != "/"+DBNAME:
        raise SetupInputError("Потрібна адреса проєкту rozumni-rechi-ai, база consultant.")
    if not u.password or set(u.password)=={"*"}:
        raise SetupInputError("У скопійованій адресі немає справжнього пароля. Використайте Copy snippet.")
    if (u.scheme not in ("postgresql","postgres") or host not in ({HOST,pool_host} if owner else {HOST}) or u.path != "/" + DBNAME
            or port not in (None,5432) or not u.password or u.fragment):
        raise SetupInputError("Неправильний формат адреси Neon.")
    if owner and u.username != "consultant_owner":
        raise SetupInputError("У Neon виберіть роль consultant_owner.")
    if not owner and not re.fullmatch(ROLE_PREFIX + r"[a-f0-9]{12}", u.username or ""):
        raise ValueError("Use the dedicated indexer account")
    return u

def connect(dsn, owner=False):
    import psycopg
    import certifi
    from urllib.parse import unquote
    u=check_dsn(dsn,owner)
    # Reconstruct fixed settings, ignoring URL query parameters (e.g. sslmode).
    return psycopg.connect(host=HOST,port=5432,dbname=DBNAME,user=unquote(u.username),
        password=unquote(u.password),sslmode="verify-full",sslrootcert=certifi.where(),
        connect_timeout=15,autocommit=True,application_name="rr_embeddings_v8")

def vault():
    if os.name != "nt":
        raise RuntimeError("Windows Credential Manager is required")
    from keyring.backends.Windows import WinVaultKeyring
    return WinVaultKeyring()

def prompt_secret(title, label, validator=None):
    import tkinter as tk
    from tkinter import messagebox
    root=tk.Tk()
    root.title(title)
    root.resizable(False,False)
    root.attributes("-topmost", True)
    frame=tk.Frame(root,padx=24,pady=20)
    frame.pack()
    tk.Label(frame,text=label,wraplength=480,justify="left",font=("Segoe UI",11)).pack(anchor="w",pady=(0,12))
    entry=tk.Entry(frame,width=64,show="•",font=("Segoe UI",11))
    entry.pack(fill="x")
    result=[None]
    def paste():
        try:
            entry.delete(0,"end")
            entry.insert(0,root.clipboard_get().strip())
        except tk.TclError:
            messagebox.showerror("Буфер обміну","Спочатку скопіюйте потрібні дані.",parent=root)
    def accept(event=None):
        value=entry.get().strip()
        if not value:
            messagebox.showerror("Порожнє поле","Вставте скопійовані дані.",parent=root);return
        if validator:
            try: value=validator(value)
            except (ValueError, EmbeddingError) as exc:
                messagebox.showerror("Перевірка",str(exc),parent=root)
                entry.focus_force();return
        result[0]=value
        entry.delete(0,"end")
        root.destroy()
    buttons=tk.Frame(frame);buttons.pack(fill="x",pady=(14,0))
    tk.Button(buttons,text="Вставити з буфера",command=paste,padx=10,pady=5).pack(side="left")
    tk.Button(buttons,text="Далі",command=accept,padx=18,pady=5).pack(side="right")
    root.bind("<Return>",accept)
    root.update_idletasks()
    x=(root.winfo_screenwidth()-root.winfo_reqwidth())//2
    y=(root.winfo_screenheight()-root.winfo_reqheight())//2
    root.geometry(f"+{x}+{y}")
    entry.focus_force()
    root.mainloop()
    if result[0] is None:raise KeyboardInterrupt
    return result[0]

def setup():
    from psycopg import sql
    from urllib.parse import quote
    v=vault()
    if v.get_password(SERVICE,"neon"):
        print("Already configured. Choose Status or Index."); return
    print("Open Neon -> rozumni-rechi-ai -> Connect, database consultant, consultant_owner.")
    print("Turn OFF connection pooling. Copy the connection URL. It is not sent to this chat.")
    def validate_owner(value):
        check_dsn(value,owner=True)
        return value
    owner=prompt_secret("Підключення до Neon","У Neon натисніть Copy snippet. Потім натисніть «Вставити з буфера» нижче. Адреса залишиться прихованою.",validate_owner)
    key=prompt_secret("Ключ Gemini","Скопіюйте повний ключ у Google AI Studio. Підтримуються старі AIza та нові AQ. ключі. «Далі» перевірить доступ до моделі без генерації ембедінгів.",verify_api_key)
    print("Gemini API: OK (перевірено доступ до моделі, без векторизації).")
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
    except SetupInputError as e:
        print(str(e));sys.exit(1)
    except EmbeddingError as e:
        print(str(e)+". Already committed vectors are safe. Check quota/key and rerun.");sys.exit(1)
    except Exception as e:
        print("Stopped safely:",type(e).__name__,". Check configuration. No credentials printed.")
        sys.exit(1)
