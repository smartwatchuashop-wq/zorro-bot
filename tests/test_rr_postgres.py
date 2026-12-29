"""Real PostgreSQL/pgvector integration tests, opt-in via RR_TEST_DATABASE_URL."""
import os
import unittest
from pathlib import Path
from rr_ai import security, catalog
from rr_ai.sync import sync

DSN=os.environ.get('RR_TEST_DATABASE_URL')
@unittest.skipUnless(DSN,'isolated test database not configured')
class RealPostgres(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.conn=psycopg.connect(DSN,autocommit=True)
        self.conn.execute(Path('rr_ai/schema.sql').read_text())
        self.conn.execute('TRUNCATE rr_ai.product,rr_ai.request_nonce,rr_ai.request_quota')
        self.addCleanup(self.conn.close)
    def test_real_quota(self):
        limits={'global_day':2,'client_day':5,'client_minute':1}
        self.assertTrue(security.reserve_db(self.conn,'a'*64,'1'*32,limits,now=120))
        self.assertFalse(security.reserve_db(self.conn,'a'*64,'1'*32,limits,now=120))
        self.assertFalse(security.reserve_db(self.conn,'a'*64,'2'*32,limits,now=120))
        self.assertTrue(security.reserve_db(self.conn,'b'*64,'3'*32,limits,now=120))
        self.assertFalse(security.reserve_db(self.conn,'c'*64,'4'*32,limits,now=120))
        count=self.conn.execute("SELECT used FROM rr_ai.request_quota WHERE scope='global-day'").fetchone()[0]
        self.assertEqual(count,2)
    def test_sync_search(self):
        p=catalog.normalize({'id':1,'sku':'BT-1','name':'Годинник тест','prices':{'currency_code':'UAH','currency_minor_unit':2,'price':'100000'},'is_in_stock':True,'permalink':'https://rozumni-rechi.com.ua/product/test/'})
        self.assertEqual(sync(self.conn,[p]),1)
        self.assertEqual(catalog.search(self.conn,'BT-1',None)[0]['site_id'],1)
        self.assertEqual(catalog.search(self.conn,'BT-1',None,max_price=900),[])
        p['price']=800;sync(self.conn,[p]);self.assertEqual(catalog.search(self.conn,'BT-1',None,max_price=900)[0]['site_id'],1)
