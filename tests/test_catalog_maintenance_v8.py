import hashlib
import unittest
from unittest.mock import MagicMock, patch
from catalog_import_v8 import normalize_product, guard_snapshot
from datetime import datetime, timezone
from catalog_maintenance_v8 import plan_snapshot, index_pending, INDEX_MODEL, FETCH, WRITE
from test_catalog_import_v8 import item


class MaintenanceTest(unittest.TestCase):
    def test_price_and_stock_do_not_invalidate_embedding(self):
        old = normalize_product(item())
        raw = item()
        raw.update(price='500', stock_status='outofstock', stock_quantity=0)
        updated = normalize_product(raw)
        existing = [(old['site_id'], old['content_hash'], old['price'], old['available'], old['stock_quantity'], old['product_status'])]
        plan = plan_snapshot([updated], existing)
        self.assertEqual(plan['commercial_only'], 1)
        self.assertEqual(plan['changed_content'], 0)
        self.assertEqual(updated['content_hash'], old['content_hash'])

    def test_new_changed_and_removed_products(self):
        old = normalize_product(item())
        missing = normalize_product(item(2))
        raw = item()
        raw['description'] = 'Нові характеристики'
        existing = [(x['site_id'], x['content_hash'], x['price'], x['available'], x['stock_quantity'], x['product_status']) for x in (old,missing)]
        result = plan_snapshot([normalize_product(raw), normalize_product(item(3))], existing)
        self.assertEqual((result['new'],result['changed_content'],result['missing']), (1,1,1))

    def test_mass_content_drift_and_replacement_blocked(self):
        now=datetime.now(timezone.utc)
        before=[(str(i),'a') for i in range(100)]
        unchanged=[{'site_id':str(i),'content_hash':'a'} for i in range(100)]
        # Entirely new supplier products are allowed while original IDs remain.
        guard_snapshot(unchanged+[{'site_id':'new','content_hash':'b'}],before,now)
        with self.assertRaises(ValueError):
            guard_snapshot([{'site_id':str(i),'content_hash':'b'} for i in range(100)],before,now)
        with self.assertRaises(ValueError):
            guard_snapshot([{'site_id':str(i+100),'content_hash':'a'} for i in range(100)],before,now)

    def connection(self, rows, locked=True, changed=1):
        conn=MagicMock()
        cur=conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=(locked,)
        cur.fetchall.return_value=rows
        cur.rowcount=changed
        return conn,cur

    @patch('catalog_maintenance_v8.embed')
    def test_no_pending_no_paid_calls(self, embed):
        conn,cur=self.connection([])
        self.assertEqual(index_pending(conn,'key',10)['attempted'],0)
        embed.assert_not_called()
        cur.execute.assert_any_call(FETCH,(INDEX_MODEL,10))

    @patch('catalog_maintenance_v8.embed', return_value='[1]')
    def test_only_pending_rows_and_version_guard(self, embed):
        doc='changed content'
        checksum=hashlib.sha256(doc.encode()).hexdigest()
        conn,cur=self.connection([('1','name',doc,checksum)],changed=0)
        result=index_pending(conn,'key',1)
        self.assertEqual((result['attempted'],result['saved']),(1,0))
        embed.assert_called_once_with('key',doc,title='name')
        cur.execute.assert_any_call(WRITE,(INDEX_MODEL,'[1]','1',checksum,doc))

    @patch('catalog_maintenance_v8.embed')
    def test_lock_prevents_duplicate_server_job(self, embed):
        conn,_=self.connection([],locked=False)
        self.assertTrue(index_pending(conn,'key',10)['busy'])
        embed.assert_not_called()

    @patch('catalog_maintenance_v8.embed')
    def test_invalid_hash_no_charge(self, embed):
        conn,_=self.connection([('1','name','doc','bad')])
        with self.assertRaises(ValueError):index_pending(conn,'key',10)
        embed.assert_not_called()

    @patch('catalog_maintenance_v8.embed')
    def test_no_unbounded_budget(self, embed):
        conn,_=self.connection([])
        with self.assertRaises(ValueError):index_pending(conn,'key',101)
        embed.assert_not_called()


if __name__=='__main__':
    unittest.main()
