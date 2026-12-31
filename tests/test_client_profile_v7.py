import copy
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from rr_v7.store_profile import DEFAULT, PROFILE, validate_profile, load_profile, verify_database_identity
from configure_client_v7 import build, render_widget, ROOT


class ClientProfileTest(unittest.TestCase):
    def sample(self):
        return json.loads((ROOT/'client_profiles/example.json').read_text())

    def test_default_store_unchanged(self):
        p=validate_profile(DEFAULT)
        self.assertEqual(p.origin,'https://rozumni-rechi.com.ua')
        self.assertTrue(p.exact_sku('BT-123'))
        self.assertEqual(p.public_widget()['suggestions'][0],'Чоловічі годинники до 2000 грн')

    def test_other_store_domain_and_sku(self):
        p=validate_profile(self.sample())
        self.assertTrue(p.exact_sku('EL-12'))
        self.assertTrue(p.exact_sku('ACC-123'))
        self.assertFalse(p.exact_sku('BT-123'))
        for url in ('https://rozumni-rechi.com.ua/product/x','https://example.com.evil.com/','https://example.com@evil.com/',
                    'https://@example.com/','https://example.com:9000/','https://example.com/\\evil','http://example.com/'):
            self.assertFalse(p.safe_url(url),url)
        self.assertEqual(p.safe_url('https://example.com/product/x'),'https://example.com/product/x')

    def test_fail_on_invalid_configuration(self):
        for update in ({'origin':'https://example.com/path'},{'locale':'en-US'},{'currency':'USD'},
                       {'sku_prefixes':['.*']},{'theme':{'accent':'red'}},{'faq':{'order':{'text':'ok','label':'x','path':'//evil.com'}}}):
            raw=self.sample();raw.update(update)
            with self.assertRaises(ValueError):validate_profile(raw)
        with patch.dict(os.environ,{'RR_STORE_PROFILE_JSON':''}):
            with self.assertRaises(RuntimeError):load_profile()

    def test_new_shop_does_not_use_default_faq_or_watch_category(self):
        # Fresh process verifies settings are wired through real modules, not just validation.
        env={**os.environ,'RR_STORE_PROFILE_JSON':json.dumps(self.sample(),ensure_ascii=False)}
        code="""from rr_v7 import main,store,consultation_v7,hybrid_search
from catalog_import_v8 import ORIGIN,trusted_url
from search_v8 import build_params
assert ORIGIN=='https://example.com'
assert main.category_from_text('Потрібен павербанк')=='Павербанки'
assert main.category_from_text('Чоловічий годинник') is None
assert 'Приклад магазину' in consultation_v7.PLANNER
assert 'Розумні речі' not in store.store_answer('Як оформити замовлення?')[0]
assert store.store_answer('Як оформити замовлення?')[1]==[]
assert build_params('ACC-4')['sku_only']
assert 'lower(p.sku)=lower(%s)' in hybrid_search.make_queries('EL-321',{})['lexical'][0]
assert trusted_url('https://rozumni-rechi.com.ua/product/1/') is None
assert main.root()['name']=='Приклад магазину AI'"""
        subprocess.run([sys.executable,'-c',code],cwd=ROOT,env=env,check=True,capture_output=True)

    def test_database_identity_fails_closed(self):
        profile=validate_profile(self.sample())
        conn=MagicMock()
        cur=conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=('another-shop','https://another.example')
        with self.assertRaises(RuntimeError):verify_database_identity(conn,profile)
        cur.fetchone.return_value=None
        with self.assertRaises(RuntimeError):verify_database_identity(conn,profile)
        cur.fetchone.return_value=(profile.shop_id,profile.origin)
        verify_database_identity(conn,profile)

    def test_build_and_no_overwrite(self):
        raw=self.sample()
        raw['name']='Тест </script><script>alert(1)</script>'
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'merchant'
            build(raw,out)
            widget=(out/'widget.html').read_text()
            self.assertIn('\\u003c/script\\u003e',widget)
            self.assertNotIn('</script><script>alert(1)</script>',widget)
            self.assertIn("define('RR_AI_STORE_ORIGIN', 'https://example.com')",(out/'wp-config.example.txt').read_text())
            self.assertIn("VALUES ('example-electronics','https://example.com')",(out/'bootstrap_NEW_DATABASE_ONLY.sql').read_text())
            with self.assertRaises(FileExistsError):build(raw,out)

    @unittest.skipUnless(shutil.which('node'),'Node.js not installed')
    def test_widget_scripts_and_cross_domain_rejection(self):
        import re
        template=render_widget(validate_profile(self.sample()),(ROOT/'wordpress/rr-v7-widget.html').read_text())
        scripts=re.findall(r'<script>(.*?)</script>',template,re.S)
        for script in scripts:
            subprocess.run(['node','--check'],input=script,text=True,check=True,capture_output=True)
        # The full widget must stop before any network/UI initialization on the wrong domain.
        test="""const vm=require('vm');
const root={style:{}};
const sandbox={window:{location:{origin:'https://wrong.example'}},document:{getElementById:()=>root}};
vm.createContext(sandbox);
""" + 'vm.runInContext('+json.dumps(scripts[0])+',sandbox);\nvm.runInContext('+json.dumps(scripts[1])+',sandbox);' + """
if(root.style.display!=='none')throw Error('mismatched domain allowed');
"""
        subprocess.run(['node','-e',test],check=True,capture_output=True)
        # Test the actual link validator with the standard URL parser.
        match=re.search(r'  function safeStoreUrl\(raw\) \{.*?\n  \}',scripts[1],re.S)
        self.assertIsNotNone(match)
        test="""const profile={origin:'https://example.com'};
const document={createElement:()=>({set href(v){this.u=new URL(v)},get href(){return this.u.href},get protocol(){return this.u.protocol},get hostname(){return this.u.hostname},get username(){return this.u.username},get password(){return this.u.password},get port(){return this.u.port}})};
"""+match.group(0)+"""
if(!safeStoreUrl('https://example.com/product/1'))throw Error('valid link rejected');
for(const x of ['https://rozumni-rechi.com.ua/product/1','https://example.com.evil.com','https://example.com@evil.com','http://example.com','https://example.com:9999'])if(safeStoreUrl(x))throw Error('unsafe URL accepted');
"""
        subprocess.run(['node','-e',test],check=True,capture_output=True)

    def test_default_widget_profile_matches_server(self):
        import re
        template=(ROOT/'wordpress/rr-v7-widget.html').read_text()
        raw=re.search(r'window.RR_V7_STORE_PROFILE = (.*?);',template).group(1)
        self.assertEqual(json.loads(raw),PROFILE.public_widget())


if __name__=='__main__':
    unittest.main()
