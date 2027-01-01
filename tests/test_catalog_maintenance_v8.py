import hashlib
import unittest
from unittest.mock import MagicMock, Mock, patch
from catalog_import_v8 import normalize_product, guard_snapshot
from datetime import datetime, timezone
from catalog_maintenance_v8 import plan_snapshot, index_pending, INDEX_MODEL, FETCH, WRITE, database_target, run_maintenance, MAINTENANCE_LOCK, catalog_status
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

    def test_supplier_groups_include_new_and_unassigned_without_changing_hashes(self):
        first=normalize_product(item())
        raw=item(2); raw['sku']='GE-X82'; second=normalize_product(raw)
        raw=item(3); raw['sku']='UNKNOWN-1'; third=normalize_product(raw)
        before=[(first['site_id'],first['content_hash'],first['price'],first['available'],first['stock_quantity'],first['product_status'])]
        result=plan_snapshot([first,second,third],before,prefixes=['BT','GE'])
        self.assertEqual(result['sku_groups']['BT']['unchanged'],1)
        self.assertEqual(result['sku_groups']['GE']['new'],1)
        self.assertEqual(result['sku_groups']['unassigned']['new'],1)
        self.assertEqual(sum(g['published'] for g in result['sku_groups'].values()),3)
        self.assertEqual(result['changed_content'],0)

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

    def test_direct_verified_database_target(self):
        url='postgresql://sync:password@ep-test.example.net/catalog?sslmode=verify-full'
        self.assertEqual(database_target(url), ('ep-test.example.net',5432,'catalog'))
        self.assertEqual(database_target(url.replace('sync:password','index:other')),database_target(url))
        self.assertNotEqual(database_target(url.replace('/catalog?','/other?')),database_target(url))
        for bad in (url.replace('verify-full','require'),url.replace('ep-test','ep-test-pooler'),
                    url+'&host=another.example.net',url+'&dbname=another',url+'&sslmode=disable',
                    url.replace('ep-test.example.net','a.example.net,b.example.net'),
                    url.replace('postgresql','https')):
            with self.subTest(bad=bad),self.assertRaises(ValueError): database_target(bad)

    @patch('catalog_maintenance_v8.write_snapshot')
    def test_duplicate_maintenance_does_not_fetch_or_write(self, write):
        conn,cur=self.connection([],locked=False)
        fetch=Mock()
        self.assertEqual(run_maintenance(conn,fetch,apply=True),{'busy':True})
        cur.execute.assert_called_once_with('SELECT pg_try_advisory_lock(%s)',(MAINTENANCE_LOCK,))
        fetch.assert_not_called()
        write.assert_not_called()

    @patch('catalog_maintenance_v8.write_snapshot')
    def test_failed_fetch_unlocks_and_never_writes(self, write):
        conn,cur=self.connection([])
        with self.assertRaises(ValueError):
            run_maintenance(conn,Mock(side_effect=ValueError('bad page')),apply=True)
        cur.execute.assert_any_call('SELECT pg_advisory_unlock(%s)',(MAINTENANCE_LOCK,))
        write.assert_not_called()

    @patch('catalog_maintenance_v8.index_pending')
    @patch('catalog_maintenance_v8.write_snapshot')
    def test_bad_index_connection_stops_before_woo_or_write(self,write,index):
        conn,_=self.connection([])
        index_conn,index_cur=self.connection([])
        index_cur.execute.side_effect=RuntimeError('no read permission')
        fetch=Mock()
        with self.assertRaises(RuntimeError):
            run_maintenance(conn,fetch,apply=True,index_conn=index_conn,key='key',limit=3)
        fetch.assert_not_called();write.assert_not_called();index.assert_not_called()

    @patch('catalog_maintenance_v8.index_pending')
    @patch('catalog_maintenance_v8.write_snapshot', return_value=1)
    def test_preview_writes_nothing_and_apply_uses_bounded_index(self,write,index):
        conn,cur=self.connection([])
        idx,_=self.connection([])
        fetch=Mock(return_value=[normalize_product(item())])
        preview=run_maintenance(conn,fetch)
        self.assertEqual(preview['preview']['new'],1)
        write.assert_not_called();index.assert_not_called()
        self.assertFalse(any('advisory' in str(x) for x in cur.execute.call_args_list))
        result=run_maintenance(conn,fetch,apply=True,index_conn=idx,key='key',limit=3,rpm=20)
        self.assertEqual(result['changed_rows'],1)
        index.assert_called_once_with(idx,'key',3,20)
        cur.execute.assert_any_call('SELECT pg_advisory_unlock(%s)',(MAINTENANCE_LOCK,))

    def test_database_status_uses_only_database_reads(self):
        conn,cur=self.connection([])
        idx,idxcur=self.connection([])
        now=datetime.now(timezone.utc)
        cur.fetchone.side_effect=[(1103,761),(now,)]
        idxcur.fetchone.return_value=(0,)
        self.assertEqual(catalog_status(conn,idx),dict(published=1103,available=761,pending=0,last_success=now.isoformat()))
        self.assertTrue(all(call.args[0].startswith('SELECT') for call in cur.execute.call_args_list+idxcur.execute.call_args_list))


if __name__=='__main__':
    unittest.main()
