import unittest
from decimal import Decimal
from unittest.mock import patch
import search_v8

class SearchTest(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(search_v8.build_params(' bt-4209 ')['sku_only'])
        self.assertFalse(search_v8.build_params('годинник Skmei')['sku_only'])
    def test_validation(self):
        for value in ('','  ','x'*161):
            with self.assertRaises(ValueError): search_v8.build_params(value)
        for value in (-1,0,float('inf'),float('nan')):
            with self.assertRaises(ValueError): search_v8.build_params('test',max_price=value)
        for value in (0,25,True):
            with self.assertRaises(ValueError): search_v8.build_params('test',limit=value)
        for vector in ([1]*767,[0]*768,[float('nan')]*768,'[1]'):
            with self.assertRaises(ValueError): search_v8.build_params('test',vector=vector)
    def test_model_and_normalization(self):
        p=search_v8.build_params('test',vector=[2]+[0]*767,max_price=1234)
        self.assertEqual(p['index_model'],'gemini-embedding-2:768:rr-v1')
        self.assertEqual(p['max_price'],Decimal('1234'))
        self.assertTrue(p['vector'].startswith('[1,0,'))
    def test_query_uses_shared_embedding(self):
        with patch('search_v8.embed',return_value='[1,0]') as m:
            self.assertEqual(search_v8.query_embedding('test-key','test'),[1,0])
            m.assert_called_once_with('test-key','test')

if __name__=='__main__': unittest.main()
