import json
import os
import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from rr_ai import catalog, security, api

SECRET='x'*36
CLIENT='a'*64
NONCE='b'*32


def signed(body,ts=None,nonce=NONCE):
    ts=str(int(time.time()) if ts is None else ts)
    return {'content-type':'application/json','x-rr-time':ts,'x-rr-nonce':nonce,'x-rr-client':CLIENT,'x-rr-signature':security.signature(SECRET,ts,nonce,CLIENT,body)}


def sample():
    return {'id':12135,'name':'<b>Ремінець</b>', 'sku':'BT-4209','permalink':'https://rozumni-rechi.com.ua/product/test/', 'prices':{'currency_code':'UAH','currency_minor_unit':2,'price':'39500'}, 'is_in_stock':True,'categories':[{'name':'Ремінці'}],'attributes':[{'name':'Ширина','terms':[{'name':'18 мм'}]}], 'images':[]}

class SecurityTest(unittest.TestCase):
    def test_signature(self):
        b=b'{"message":"hello"}';self.assertEqual(security.authenticate(SECRET,signed(b),b),(CLIENT,NONCE))
    def test_modified_body(self):
        b=b'{"message":"hello"}';self.assertIsNone(security.authenticate(SECRET,signed(b),b+b' '))
    def test_expired(self):
        b=b'{}';self.assertIsNone(security.authenticate(SECRET,signed(b,int(time.time())-61),b))
    def test_short_secret(self):
        self.assertIsNone(security.authenticate('short',signed(b'{}'),b'{}'))
    def test_privacy(self):
        for s in ('моя адреса Київ','test@example.com','+380 99 123 45 67','пароль 123','4111 1111 1111 1111'):
            self.assertTrue(security.contains_private_data(s),s)
        self.assertFalse(security.contains_private_data('Годинник до 2000 грн'))
    def test_url(self):
        for s in ('https://rozumni-rechi.com.ua.evil.org/a','https://rozumni-rechi.com.ua@evil.org','javascript:alert(1)','https://evil@rozumni-rechi.com.ua/','https://rozumni-rechi.com.ua:444/a'):
            self.assertEqual(catalog.safe_url(s),'')
    def test_catalog(self):
        x=sample();a=catalog.normalize(x);self.assertEqual(str(a['price']),'395');self.assertEqual(a['name'],'Ремінець')
        x['prices']['price']='45000';x['is_in_stock']=False;b=catalog.normalize(x);self.assertEqual(a['content_hash'],b['content_hash']);self.assertFalse(b['available'])
        x['attributes'][0]['terms'][0]['name']='20 мм';self.assertNotEqual(a['content_hash'],catalog.normalize(x)['content_hash'])
    def test_fusion(self):self.assertEqual(catalog.fuse([(1,[1,2]),(1,[2,3])])[0],2)

class APITest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(api.app); self.env=patch.dict(os.environ,{'RR_PROXY_SECRET':SECRET});self.env.start();self.addCleanup(self.env.stop)
    def test_unsigned(self):
        with patch.object(api,'reserve') as quota, patch.object(api,'handle') as handler:
            self.assertEqual(self.client.post('/api/chat',json={'message':'test'}).status_code,401);quota.assert_not_called();handler.assert_not_called()
    def test_oversize(self):
        self.assertEqual(self.client.post('/api/chat',content=b'x'*8193,headers=signed(b'x'*8193)).status_code,413)
    def test_unknown_fields(self):
        b=b'{"message":"hello","state":{}}';self.assertEqual(self.client.post('/api/chat',content=b,headers=signed(b)).status_code,400)
    def test_limit_and_replay_stop_model(self):
        b=b'{"message":"hello"}'
        with patch.object(api,'reserve',side_effect=[True,False]),patch.object(api,'handle',return_value={'reply':'hello','products':[]}) as call:
            self.assertEqual(self.client.post('/api/chat',content=b,headers=signed(b)).status_code,200)
            self.assertEqual(self.client.post('/api/chat',content=b,headers=signed(b)).status_code,429);self.assertEqual(call.call_count,1)
    def test_fail_closed(self):
        b=b'{"message":"hello"}'
        with patch.object(api,'reserve',side_effect=RuntimeError),patch.object(api,'handle') as call:
            self.assertEqual(self.client.post('/api/chat',content=b,headers=signed(b)).status_code,503);call.assert_not_called()
    def test_private_not_sent_to_model(self):
        with patch('rr_ai.model.plan') as p:
            self.assertIn('Не надсилайте',api.handle('мій телефон +380991234567')['reply']);p.assert_not_called()

if __name__=='__main__':unittest.main()
