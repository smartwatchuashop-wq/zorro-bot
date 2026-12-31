"""V7 parity tests: no paid API calls, no production DB writes."""
import json
import os
import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from rr_v7 import api, main, consultation_v7 as c, evidence_v7, grounded_answer, hybrid_search, security

SECRET='x'*36
def prod(i,price=1000,category='Чоловічі годинники',attrs=None):
    return dict(site_id=str(i),sku='BT-'+str(i),name='Model '+str(i),vendor='Skmei',price=price,category=category,
                url='https://rozumni-rechi.com.ua/product/test-'+str(i)+'/',image='',available=True,
                description='',attributes=attrs if attrs is not None else {'Матеріал ремінця':'Сталь','GPS':'Так'})

def plan(actions,**more):
    return dict(actions=actions,mode='refine',**more)

def run(message,p,shown=None,pool=None,state=None,current=None):
    shown=shown or []
    state=state or {'product_ids':[x['site_id'] for x in shown]}
    with patch.object(c,'_model_call',return_value=p),patch.object(main,'get_ids',return_value=shown),patch.object(main,'shortlist',return_value=pool or []),patch.object(c,'_rerank',side_effect=lambda q,rows,s,m:rows[:3]),patch.object(main,'sales_reply',side_effect=lambda purpose,*args:purpose),patch.object(main,'find_current_product',return_value=prod(3)):
        return c.run(main.ChatIn(message=message,state=state,current_product=current))

class Parity(unittest.TestCase):
    def test_search_and_cards(self):
        r=run('Покажи Skmei до 1500 грн',plan(['search'],filters_delta={'brand':'Skmei','max_price':1500}),pool=[prod(1),prod(2)])
        self.assertEqual(r['reply'],'search')
        self.assertEqual(r['state']['filters']['max_price'],1500)
        self.assertEqual(r['state']['product_ids'],['1','2'])
        self.assertTrue(r['products'][0]['url'].startswith('https://rozumni-rechi.com.ua/'))
    def test_compare_and_recommend(self):
        r=run('Порівняй обидва і який кращий?',plan(['compare','recommend']),shown=[prod(1),prod(2)])
        self.assertEqual(r['reply'],'compare_and_recommend')
    def test_compare_both_even_if_planner_picks_one(self):
        for text in ('Порівняй їх і скажи, який кращий', 'Порівняй обидва', 'Який з них кращий?', 'Порівняй ці моделі'):
            with self.subTest(text=text):
                r=run(text,plan(['compare','recommend'],positions=[1]),shown=[prod(1),prod(2)])
                self.assertEqual(r['reply'],'compare_and_recommend')
                self.assertEqual(r['state']['product_ids'],['1','2'])
    def test_compare_explicit_single_does_not_guess_second(self):
        r=run('Порівняй перший з Casio',plan(['compare','recommend'],ids=['1']),shown=[prod(1),prod(2)])
        self.assertIn('назвіть хоча б дві',r['reply'])
    def test_compare_with_alternatives_keeps_prior_products(self):
        r=run('Порівняй їх і покажи інші',dict(actions=['compare','search'],mode='new',positions=[1]),
              shown=[prod(1),prod(2)],pool=[prod(1),prod(3)])
        self.assertEqual(r['reply'],'compare\n\nsearch')
        self.assertEqual(r['state']['product_ids'],['3'])
    def test_compare_two_of_three_with_single_planner_id(self):
        r=run('Порівняй ці два',plan(['compare'],ids=['1']),shown=[prod(1),prod(2),prod(3)])
        self.assertIn('Які саме дві',r['reply'])
    def test_combined_fallback_has_one_question_and_conditional_price_choice(self):
        with patch.object(main,'gemini') as gemini:
            reply=c._combined_fallback([prod(1,795),prod(2,595)],'Який кращий?',{}, {})
        self.assertEqual(reply.count('?'),1)
        self.assertIn('Model 1',reply)
        self.assertIn('Model 2',reply)
        self.assertIn('200 ₴',reply)
        self.assertIn('Якщо головне — економія',reply)
        gemini.assert_not_called()
    def test_compare_ambiguous(self):
        r=run('Порівняй ці дві',plan(['compare'],positions=[1,2]),shown=[prod(1),prod(2),prod(3)])
        self.assertIn('Які саме дві',r['reply'])
    def test_missing_reference_not_shifted(self):
        r=run('Опиши перший',plan(['describe'],positions=[1]),shown=[prod(2)],state={'product_ids':['1','2']})
        self.assertIn('більше не доступна',r['reply'])
    def test_describe_current(self):
        r=run('Розкажи про товар на сторінці',plan(['describe']),current='Model 3')
        self.assertEqual(r['reply'],'describe')
    def test_recommend(self):
        r=run('Який порадиш?',plan(['recommend']),shown=[prod(1),prod(2)])
        self.assertEqual(r['reply'],'recommend')
    def test_relative_budget_and_new_alternatives(self):
        r=run('Покажи дешевші інші',plan(['search'],relative_price='cheaper',new_alternatives=True),
              shown=[prod(1),prod(2,1300)],pool=[prod(1),prod(3,800)])
        self.assertEqual(r['state']['filters']['max_price'],999)
        self.assertEqual(r['state']['product_ids'],['3'])
    def test_rejected_product_memory(self):
        r=run('Цей не подобається, покажи інший',plan(['search'],profile_update={'reject_ids':['1']}),
              shown=[prod(1)],pool=[prod(1),prod(4)])
        self.assertEqual(r['state']['buyer_profile']['rejected_ids'],['1'])
        self.assertEqual(r['state']['product_ids'],['4'])
    def test_hard_requirements_and_unknown(self):
        p=prod(1,attrs={'GPS':'Так'})
        self.assertFalse(main.passes_hard_filters(p,{'sim':False}))
        self.assertFalse(main.passes_hard_filters(p,{'strap':'steel'}))
        self.assertFalse(evidence_v7.eligible(p,{'preferences':[{'feature':'компас','status':'avoid'}]})[0])
        self.assertTrue(evidence_v7.eligible(p,{'preferences':[{'feature':'компас','status':'indifferent'}]})[0])
    def test_refinement_and_category_switch(self):
        self.assertEqual(main.merge_filter_state({'max_price':1500,'calling':True},{'mode':'refine'},'А без SIM')['calling'],True)
        self.assertNotIn('calling',main.merge_filter_state({'category':'Смарт годинники','calling':True},{'mode':'new'},'Потрібен ремінець'))
        self.assertEqual(main.category_from_text('Потрібен ремінець'),'Ремінці')
    def test_current_domain_only(self):
        p=prod(1);p['url']='https://zorro.com.ua/x'
        self.assertEqual(main.render_product(p)['url'],'')
        p['url']='https://rozumni-rechi.com.ua@evil.com/x'
        self.assertEqual(main.render_product(p)['url'],'')
    def test_store_info_not_invented(self):
        r=run('Як доставка?',plan(['store_info']))
        self.assertIn('Розумні речі',r['reply'])
    def test_grounded_numbers_and_claims(self):
        p=prod(1)
        self.assertFalse(grounded_answer.validate_response('Ціна 95437 грн, чудовий товар.',[p],'Покажи годинник'))
        self.assertFalse(grounded_answer.validate_response('Він міцніший за інші моделі.',[p],'Покажи годинник'))
    def test_sql_current_schema_hash_and_filters(self):
        queries=hybrid_search.make_queries('Skmei',{'category':'Чоловічі годинники','min_price':100,'max_price':1500,'brand':'Skmei'},'[1]')
        for sql,args in queries.values():
            self.assertIn('public.catalog_products',sql);self.assertIn("p.product_status='publish'",sql)
            self.assertIn('p.price<=%s',sql);self.assertNotIn('zorro_products',sql)
        self.assertIn('s.content_hash=p.content_hash',queries['semantic'][0])
        self.assertIn('s.document=p.search_document',queries['semantic'][0])
        self.assertNotIn('product_search',queries['lexical'][0])
    def test_explicit_sku_does_not_fall_back_to_other_items(self):
        with patch.object(main,'ranked_ids',return_value={}),patch.object(main,'legacy_shortlist',return_value=[]) as fn:
            self.assertEqual(main.shortlist({},'Покажи BT-999999',3),[])
            self.assertEqual(fn.call_args.args[0]['sku'],'BT-999999')

def signed(body,path='/api/chat'):
    ts=str(int(time.time())); nonce='b'*32; client='a'*64
    return {'content-type':'application/json','x-rr-time':ts,'x-rr-nonce':nonce,'x-rr-client':client,
            'x-rr-signature':security.signature(SECRET,ts,nonce,client,body,path)}

class Gateway(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(api.app)
        env=patch.dict(os.environ,{'RR_PROXY_SECRET':SECRET});env.start();self.addCleanup(env.stop)
    def test_unsigned(self):
        with patch.object(api,'reserve') as reserve:
            self.assertEqual(self.client.post('/api/chat',json={'message':'test'}).status_code,401)
            reserve.assert_not_called()
    def test_state_preserved(self):
        body=json.dumps({'message':'compare','history':[{'role':'user','content':'Skmei'}],'state':{'product_ids':['1','2'],'filters':{'max_price':1000}}}).encode()
        with patch.object(api,'reserve',return_value=True),patch.object(api,'execute_chat',return_value={'reply':'ok','products':[]}) as call:
            self.assertEqual(self.client.post('/api/chat',content=body,headers=signed(body)).status_code,200)
            self.assertEqual(call.call_args.args[0].state['product_ids'],['1','2'])
    def test_private_history(self):
        body=json.dumps({'message':'test','history':[{'role':'user','content':'test@example.com'}]}).encode()
        with patch.object(api,'reserve') as reserve,patch.object(api,'execute_chat') as model:
            self.assertEqual(self.client.post('/api/chat',content=body,headers=signed(body)).status_code,200)
            reserve.assert_not_called();model.assert_not_called()
    def test_rate_limit(self):
        body=b'{"message":"test"}'
        with patch.object(api,'reserve',return_value=False),patch.object(api,'execute_chat') as call:
            self.assertEqual(self.client.post('/api/chat',content=body,headers=signed(body)).status_code,429)
            call.assert_not_called()
    def test_callback_path_bound_consent(self):
        body=b'{"phone":"+380991234567","consent":true}'
        with patch.object(api,'reserve',return_value=True),patch.object(main,'callback',return_value={'status':'success'}) as fn:
            self.assertEqual(self.client.post('/api/callback',content=body,headers=signed(body)).status_code,401)
            self.assertEqual(self.client.post('/api/callback',content=body,headers=signed(body,'/api/callback')).status_code,200)
            fn.assert_called_once()
    def test_callback_without_consent(self):
        body=b'{"phone":"+380991234567","consent":false}'
        with patch.object(main,'callback') as fn:
            self.assertEqual(self.client.post('/api/callback',content=body,headers=signed(body,'/api/callback')).status_code,400)
            fn.assert_not_called()
    def test_status_protected(self):
        self.assertEqual(self.client.get('/api/catalog-status').status_code,401)
        self.assertEqual(self.client.get('/api/quality-status').status_code,401)
    def test_generation_bounded(self):
        with patch.object(main,'chat_controller',side_effect=lambda d:main.GENERATION_BUDGET.get()):
            self.assertEqual(api.execute_chat(main.ChatIn(message='test')),4)
            self.assertIsNone(main.GENERATION_BUDGET.get())

if __name__=='__main__':unittest.main()
