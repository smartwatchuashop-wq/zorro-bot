"""Real pgvector + FTS + trigram hybrid retrieval for Zorro PostgreSQL.

Read-only at request time. Indexing and schema setup are separate explicit steps.
All branches query the eligible catalog, not a pre-selected first-80 pool.
"""
import json
import logging
import os
import re
from .store_profile import PROFILE
from typing import Any

from embedding_windows.embedding_client_v8 import INDEX_MODEL, embed, vector_literal

LOG = logging.getLogger('rr.v7.hybrid')
EMBED_MODEL = INDEX_MODEL
EMBED_DIM = 768

def connect_ro():
    from .main import db_connection
    return db_connection()

def embed_text(value: str, is_query: bool=True) -> list[float]:
    if not is_query:
        raise ValueError("runtime may only embed user searches")
    key=os.getenv("RR_GEMINI_API_KEY","")
    if not key: raise RuntimeError("query embedding not configured")
    return json.loads(embed(key,value[:470]))

ELIGIBLE = """p.product_status='publish' AND p.available=TRUE AND p.price>0
              AND p.currency='UAH' AND p.url IS NOT NULL AND p.url<>''"""

def index_status() -> dict:
    conn=connect_ro()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM public.catalog_products p WHERE "+ELIGIBLE)
            eligible=int(cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM public.catalog_products p JOIN public.product_search s USING(site_id) WHERE "+ELIGIBLE+
                        " AND s.embedding_model=%s AND s.content_hash=p.content_hash AND s.document=p.search_document AND s.embedding IS NOT NULL",(INDEX_MODEL,))
            indexed=int(cur.fetchone()[0])
            return {"ready":indexed>0,"indexed":indexed,"eligible":eligible,"model":INDEX_MODEL,"complete":indexed==eligible and eligible>0}
    finally:conn.close()

def _sql_constraints(filters: dict):
    conditions=[ELIGIBLE]
    values=[]
    if filters.get('category'):
        conditions.append('(p.category=%s OR %s=ANY(p.categories))');values.extend([filters['category']]*2)
    for field,op in (('max_price','<='),('min_price','>=')):
        if filters.get(field) is not None:
            conditions.append(f'p.price{op}%s');values.append(filters[field])
    if filters.get('brand'):
        conditions.append('lower(p.vendor)=lower(%s)');values.append(filters['brand'])
    if filters.get('sku'):
        conditions.append('lower(p.sku)=lower(%s)');values.append(filters['sku'])
    return ' AND '.join(conditions),values

def make_queries(query, filters, vector=None):
    """Original V7 independent ranks, adapted to current source + index tables."""
    where,args=_sql_constraints(filters)
    # A typed specific supplier SKU must not fall through to arbitrary matches.
    if PROFILE.exact_sku(query):
        where+=' AND lower(p.sku)=lower(%s)';args=[*args,query]
    out={
      'exact': ('SELECT p.site_id FROM public.catalog_products p WHERE '+where+' AND lower(p.sku)=lower(%s) LIMIT 20',args+[query]),
      'lexical': ('SELECT p.site_id FROM public.catalog_products p WHERE '+where+
         " AND to_tsvector('simple',coalesce(p.search_document,'')) @@ plainto_tsquery('simple',%s)"
         " ORDER BY 2*ts_rank_cd(to_tsvector('simple',p.name),plainto_tsquery('simple',%s))"
         "+ts_rank_cd(to_tsvector('simple',coalesce(p.search_document,'')),plainto_tsquery('simple',%s)) DESC,p.site_id LIMIT 80",
         args+[query,query,query]),
      'trigram': ('SELECT p.site_id FROM public.catalog_products p WHERE '+where+
         " AND greatest(word_similarity(lower(%s),lower(p.name)),similarity(lower(%s),lower(coalesce(p.vendor,''))),similarity(lower(%s),lower(coalesce(p.sku,''))))>=0.45"
         " ORDER BY greatest(word_similarity(lower(%s),lower(p.name)),similarity(lower(%s),lower(coalesce(p.vendor,''))),similarity(lower(%s),lower(coalesce(p.sku,'')))) DESC,p.site_id LIMIT 60",
         args+[query]*6)
    }
    if vector is not None:
        # At ~1100 items use exact eligible cosine order; do not lose candidates after filters.
        out['semantic']=('SELECT p.site_id FROM public.catalog_products p JOIN public.product_search s USING(site_id) WHERE '+where+
             ' AND s.embedding_model=%s AND s.content_hash=p.content_hash AND s.document=p.search_document AND s.embedding IS NOT NULL'
             ' ORDER BY s.embedding <=> %s::vector,p.site_id LIMIT 120',args+[INDEX_MODEL,vector])
    return out

def ranked_ids(query: str, filters:dict, semantic:bool=True):
    query=re.sub(r'\s+',' ',query).strip()[:470]
    if not query: return {}
    vector=None
    if semantic and not PROFILE.exact_sku(query) and not filters.get('sku'):
        try: vector=vector_literal(embed_text(query))
        except Exception as exc: LOG.warning('Query embedding unavailable: %s',type(exc).__name__)
    conn=connect_ro()
    try:
        out={}
        with conn.cursor() as cur:
            for name,(sql,params) in make_queries(query,filters,vector).items():
                cur.execute(sql,params)
                out[name]=[r[0] for r in cur.fetchall()]
        return out
    finally:conn.close()

def reciprocal_rank_fusion(branches: dict[str, list[str]], limit: int = 90) -> list[str]:
    weights = {'exact': 5.0, 'semantic': 1.25, 'lexical': 1.15, 'trigram': .8, 'fallback': .4}
    scores: dict[str, float] = {}
    for key, ids in branches.items():
        seen = set()
        for position, identifier in enumerate(ids, 1):
            identifier = str(identifier)
            if identifier in seen:
                continue
            seen.add(identifier)
            scores[identifier] = scores.get(identifier, 0.) + weights.get(key, 1.) / (60 + position)
    return sorted(scores, key=lambda k: (-scores[k], k))[:limit]

