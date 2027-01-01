import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, Mock, patch
from catalog_import_v8 import normalize_commercial,normalize_product,fetch_snapshot,COMMERCIAL_FIELDS
from catalog_commercial_v8 import plan_commercial,write_commercial,UPDATE
from catalog_maintenance_v8 import run_maintenance,full_sync_due
from test_catalog_import_v8 import item,Client,Response


def existing(p):
    return (p['site_id'],p['sku'],p['product_type'],p['price'],p['available'],p['stock_quantity'],p['url'])

class CommercialTests(unittest.TestCase):
    def test_normalization_matches_full_import(self):
        raw=item(); full=normalize_product(raw); slim=normalize_commercial(raw)
        self.assertEqual(slim,{k:full[k] for k in slim})
        raw.update(price='500',stock_quantity=0,stock_status='outofstock')
        self.assertEqual(full['content_hash'],normalize_product(raw)['content_hash'])
        report,changed=plan_commercial([normalize_commercial(raw)],[existing(full)])
        self.assertEqual(report['changed'],1);self.assertFalse(report['full_sync_required']);self.assertEqual(len(changed),1)

    def test_full_sync_required_for_added_removed_or_renamed_sku(self):
        old=normalize_product(item())
        for raw in (item(2),dict(item(),sku='OTHER-1'),dict(item(),type='variable')):
            report,changed=plan_commercial([normalize_commercial(raw)],[existing(old)])
            self.assertTrue(report['full_sync_required']);self.assertEqual(changed,[])

    def test_external_url_and_empty_snapshot_rejected(self):
        raw=item();old=normalize_product(raw);old['url']='https://wrong.example/product'
        with self.assertRaises(ValueError):plan_commercial([normalize_commercial(raw)],[existing(old)])
        with self.assertRaises(ValueError):plan_commercial([],[])

    def test_fetch_only_commercial_fields_and_validate_pagination(self):
        c=Client([Response([item()],1,1)])
        with patch.object(c,'get',wraps=c.get) as get:
            result=fetch_snapshot(c,commercial=True)
        self.assertEqual(get.call_args.kwargs['params']['_fields'],COMMERCIAL_FIELDS)
        self.assertNotIn('content_hash',result[0]);self.assertNotIn('description',result[0])

    def test_write_only_changes_commercial_fields(self):
        raw=item();old=normalize_product(raw);raw['price']='500';p=normalize_commercial(raw)
        conn=MagicMock();cur=conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=None;cur.fetchall.return_value=[existing(old)];cur.rowcount=1
        self.assertEqual(write_commercial(conn,[p],datetime.now(timezone.utc)),1)
        cur.execute.assert_any_call(UPDATE,(p['price'],p['available'],p['stock_quantity'],p['site_id'],p['sku'],p['product_type'],p['price'],p['available'],p['stock_quantity']))
        self.assertNotIn('content_hash',UPDATE);self.assertNotIn('product_search',UPDATE)

    def test_unchanged_run_does_not_update_any_products(self):
        raw=item();old=normalize_product(raw);p=normalize_commercial(raw)
        conn=MagicMock();cur=conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=None;cur.fetchall.return_value=[existing(old)]
        self.assertEqual(write_commercial(conn,[p],datetime.now(timezone.utc)),0)
        self.assertFalse(any(c.args[0]==UPDATE for c in cur.execute.call_args_list))

    @patch('catalog_maintenance_v8.index_pending')
    def test_commercial_job_rejects_any_index_budget(self,index):
        fetch=Mock()
        with self.assertRaises(ValueError):run_maintenance(MagicMock(),fetch,apply=True,commercial=True,limit=1)
        index.assert_not_called();fetch.assert_not_called()

    def test_full_sync_due_once_per_day(self):
        conn=MagicMock();cur=conn.cursor.return_value.__enter__.return_value
        now=datetime.now(timezone.utc)
        for last,want in [(None,True),((now-timedelta(hours=25),),True),((now-timedelta(hours=23),),False)]:
            cur.fetchone.return_value=last
            self.assertEqual(full_sync_due(conn,now),want)

    @patch('catalog_maintenance_v8.full_sync_due', return_value=False)
    @patch('catalog_maintenance_v8.commercial_preview',return_value={'full_sync_required':False})
    @patch('catalog_maintenance_v8.write_commercial',return_value=2)
    def test_auto_uses_light_refresh_when_possible(self,write,preview,due):
        conn=MagicMock();conn.cursor.return_value.__enter__.return_value.fetchone.return_value=(True,)
        full=Mock();light=Mock(return_value=[normalize_commercial(item())])
        r=run_maintenance(conn,full,apply=True,auto_fetch=light)
        self.assertEqual(r['mode'],'commercial');self.assertEqual(r['changed_rows'],2)
        full.assert_not_called();light.assert_called_once();write.assert_called_once()

    @patch('catalog_maintenance_v8.full_sync_due',return_value=False)
    @patch('catalog_maintenance_v8.commercial_preview',return_value={'full_sync_required':True})
    @patch('catalog_maintenance_v8.preview',return_value={'new':1})
    @patch('catalog_maintenance_v8.write_snapshot',return_value=1)
    def test_auto_falls_back_to_full_for_new_products(self,write,preview,commercial,due):
        conn=MagicMock();conn.cursor.return_value.__enter__.return_value.fetchone.return_value=(True,)
        full=Mock(return_value=[normalize_product(item())]);light=Mock(return_value=[normalize_commercial(item())])
        r=run_maintenance(conn,full,apply=True,auto_fetch=light)
        self.assertEqual(r['mode'],'full');self.assertEqual(r['changed_rows'],1)
        full.assert_called_once();light.assert_called_once();write.assert_called_once()

if __name__=='__main__': unittest.main()
