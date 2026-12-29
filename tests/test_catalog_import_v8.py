import unittest
from copy import deepcopy
from decimal import Decimal
from catalog_import_v8 import normalize_product, fetch_snapshot


def item(pid=1):
    return dict(id=pid,sku=f'BT-{pid}',name='Годинник',type='simple',status='publish',catalog_visibility='visible',price='395.00',stock_status='instock',stock_quantity=5,permalink=f'https://rozumni-rechi.com.ua/product/{pid}/',categories=[{'name':'Годинники'}],attributes=[{'name':'Бренд','options':['SKMEI']},{'name':'Колір','options':['Чорний']}],images=[],description='<p>Опис</p>',date_modified_gmt='2026-12-29T12:00:00')

class Response:
    def __init__(self,rows,total,pages): self.rows=rows; self.headers={'X-WP-Total':str(total),'X-WP-TotalPages':str(pages)}
    def raise_for_status(self): pass
    def json(self): return self.rows
class Client:
    def __init__(self,pages): self.pages=iter(pages)
    def get(self,url,params):
        assert url.endswith('/wp-json/wc/v3/products') and params['status']=='publish'
        return next(self.pages)

class ImportTests(unittest.TestCase):
    def test_normalization(self):
        x=normalize_product(item());self.assertEqual(x['price'],Decimal('395'));self.assertEqual(x['vendor'],'SKMEI');self.assertTrue(x['available']);self.assertEqual(x['stock_quantity'],5)
    def test_hash_excludes_price_and_stock(self):
        a=item(); x=normalize_product(a);a.update(price='400',stock_status='outofstock',stock_quantity=0); y=normalize_product(a);self.assertEqual(x['content_hash'],y['content_hash']);self.assertFalse(y['available']);a['description']='Новий опис';self.assertNotEqual(x['content_hash'],normalize_product(a)['content_hash'])
    def test_fail_closed_not_sellable(self):
        for update in ({'catalog_visibility':'hidden'},{'stock_quantity':0},{'stock_status':'onbackorder'},{'type':'variable'},{'price':''}):
            a=item();a.update(update);self.assertFalse(normalize_product(a)['available'])
    def test_wrong_host(self):
        a=item();a['permalink']='https://rozumni-rechi.com.ua.evil.com/product/x';self.assertRaises(ValueError,normalize_product,a)
    def test_pagination_complete(self):
        c=Client([Response([item(1),item(2)],3,2),Response([item(3)],3,2)]);self.assertEqual(len(fetch_snapshot(c,per_page=2)),3)
    def test_incomplete_or_duplicate_rejected(self):
        for second in (Response([],3,2),Response([item(1)],3,2),Response([item(3)],4,2)):
            c=Client([Response([item(1),item(2)],3,2),second]);self.assertRaises(ValueError,fetch_snapshot,c,per_page=2)
    def test_zero_catalog_rejected(self):
        self.assertRaises(ValueError,fetch_snapshot,Client([Response([],0,0)]),per_page=2)
    def test_bad_price_rejected(self):
        for v in ('NaN','-12','7.123'):
            a=item();a['price']=v;self.assertRaises(ValueError,normalize_product,a)

if __name__=='__main__':unittest.main()
