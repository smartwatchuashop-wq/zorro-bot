"""Opt-in read-only integration checks against an existing catalog snapshot."""
import os
import unittest
import search_v8

@unittest.skipUnless(os.getenv('RR_SEARCH_TEST_DATABASE_URL'),'read-only catalog test DSN not configured')
class LiveSearch(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.conn=psycopg.connect(os.environ['RR_SEARCH_TEST_DATABASE_URL'],connect_timeout=5)
        self.conn.read_only=True
        self.addCleanup(self.conn.close)
    def test_filters_and_exact(self):
        row=self.conn.execute("SELECT sku,price,category FROM public.catalog_products WHERE available AND product_status='publish' AND sku ~ '^BT-[0-9]+$' AND price>1 ORDER BY site_id LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        sku,price,category=row
        hits=search_v8.search(self.conn,sku,max_price=price,category=category)
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]['sku'],sku)
        self.assertEqual(search_v8.search(self.conn,sku,max_price=price/2),[])
    def test_stored_vector_retrieves_source(self):
        import json
        site_id,vector=self.conn.execute("SELECT p.site_id,s.embedding::text FROM public.catalog_products p JOIN public.product_search s USING(site_id) WHERE p.available AND p.product_status='publish' AND s.embedding_model=%s AND s.content_hash=p.content_hash AND s.document=p.search_document ORDER BY p.site_id LIMIT 1",(search_v8.INDEX_MODEL,)).fetchone()
        hits=search_v8.search(self.conn,'zzzxxyyzzxx',vector=json.loads(vector))
        self.assertTrue(hits)
        self.assertEqual(hits[0]['site_id'],site_id)
