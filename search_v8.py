"""Read-only hybrid retrieval against the active Rozumni Rechi catalog.

The search never writes catalog rows or calls Gemini unless the caller
explicitly invokes query_embedding(). Price and stock come from catalog_products,
not from embeddings. No supplier price or supplier-only item is returned.
"""
from decimal import Decimal
import re

from rr_v7.store_profile import PROFILE
from embedding_windows.embedding_client_v8 import INDEX_MODEL, embed, vector_literal

# One statement gives consistent inventory, price, document and vector snapshots.
# At the current catalog size an exact cosine scan of eligible rows is intentional:
# it avoids ANN losing results after availability/price/category filtering.
SEARCH_SQL = """
WITH input AS (
    SELECT %(query)s::text AS q,
           %(max_price)s::numeric AS max_price,
           %(category)s::text AS category,
           %(sku_only)s::boolean AS sku_only,
           %(vector)s::vector(768) AS v,
           %(index_model)s::text AS model
), eligible AS MATERIALIZED (
    SELECT p.site_id, p.sku, p.name, p.vendor, p.category, p.categories,
           p.price, p.url, p.image, p.attributes, p.search_document, p.content_hash
    FROM public.catalog_products p CROSS JOIN input i
    WHERE p.product_status='publish' AND p.available AND p.price>0
      AND p.currency='UAH'
      AND (i.max_price IS NULL OR p.price<=i.max_price)
      AND (i.category IS NULL OR p.category=i.category OR i.category=ANY(p.categories))
      AND (NOT i.sku_only OR lower(p.sku)=lower(i.q))
), exact_matches AS (
    SELECT e.site_id, 5.0::float8 AS weight, 1::bigint AS rank
    FROM eligible e CROSS JOIN input i WHERE lower(e.sku)=lower(i.q)
), fts_top AS (
    SELECT e.site_id,
      2*ts_rank_cd(to_tsvector('simple',e.name),plainto_tsquery('simple',i.q)) +
      ts_rank_cd(to_tsvector('simple',coalesce(e.search_document,'')),plainto_tsquery('simple',i.q)) AS score
    FROM eligible e CROSS JOIN input i
    WHERE NOT i.sku_only
      AND to_tsvector('simple',coalesce(e.search_document,'')) @@ plainto_tsquery('simple',i.q)
    ORDER BY score DESC,e.site_id LIMIT 60
), fuzzy_top AS (
    SELECT e.site_id, greatest(word_similarity(lower(i.q),lower(e.name)),
                               similarity(lower(i.q),lower(coalesce(e.vendor,'')))) AS score
    FROM eligible e CROSS JOIN input i
    WHERE NOT i.sku_only AND length(i.q)>=3
      AND greatest(word_similarity(lower(i.q),lower(e.name)),
                   similarity(lower(i.q),lower(coalesce(e.vendor,''))))>=0.45
    ORDER BY score DESC,e.site_id LIMIT 60
), semantic_top AS (
    SELECT e.site_id, s.embedding <=> i.v AS distance
    FROM eligible e JOIN public.product_search s ON s.site_id=e.site_id
    CROSS JOIN input i
    WHERE NOT i.sku_only AND i.v IS NOT NULL
      AND s.embedding_model=i.model AND s.content_hash=e.content_hash
      AND s.document=e.search_document AND s.embedding IS NOT NULL
      AND (s.embedding <=> i.v)<=0.45
    ORDER BY distance,e.site_id LIMIT 60
), ranked AS (
    SELECT * FROM exact_matches
    UNION ALL SELECT site_id,1.5,row_number() OVER (ORDER BY score DESC,site_id) FROM fts_top
    UNION ALL SELECT site_id,1.0,row_number() OVER (ORDER BY score DESC,site_id) FROM fuzzy_top
    UNION ALL SELECT site_id,1.2,row_number() OVER (ORDER BY distance,site_id) FROM semantic_top
), fused AS (
    SELECT site_id,sum(weight/(60+rank)) AS score FROM ranked GROUP BY site_id
)
SELECT e.site_id,e.sku,e.name,e.vendor,e.category,e.categories,e.price,e.url,e.image,e.attributes,
       f.score, EXISTS(SELECT 1 FROM exact_matches x WHERE x.site_id=e.site_id) AS exact_sku
FROM fused f JOIN eligible e USING (site_id)
ORDER BY exact_sku DESC,f.score DESC,e.site_id LIMIT %(limit)s
"""

def build_params(query, *, vector=None, max_price=None, category=None, limit=12):
    if not isinstance(query,str) or not query.strip() or len(query)>160:
        raise ValueError("expected a nonempty query up to 160 characters")
    query=" ".join(query.split())
    if max_price is not None:
        max_price=Decimal(str(max_price))
        if not max_price.is_finite() or max_price<=0 or max_price>10**9:
            raise ValueError("invalid price")
    if category is not None and (not isinstance(category,str) or not category.strip() or len(category)>150):
        raise ValueError("invalid category")
    if type(limit) is not int or not 1<=limit<=24:
        raise ValueError("invalid result limit")
    if vector is not None:
        # Accept only a numeric sequence, normalize identically to the indexer.
        if not isinstance(vector,(list,tuple)):
            raise ValueError("vector must be numeric values")
        vector=vector_literal(list(vector))
    # A specific supplier SKU must not silently turn into a similar product.
    sku_only=PROFILE.exact_sku(query)
    return dict(query=query,max_price=max_price,category=category,sku_only=sku_only,
                vector=vector,index_model=INDEX_MODEL,limit=limit)

def query_embedding(api_key,query):
    """One Gemini request, same 768-d query protocol as the Windows indexer."""
    import json
    return json.loads(embed(api_key,query))

def search(conn,query,**kwargs):
    """The caller owns the connection; use a SELECT-only role at runtime."""
    from psycopg.rows import dict_row
    params=build_params(query,**kwargs)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(SEARCH_SQL,params)
        return cur.fetchall()
