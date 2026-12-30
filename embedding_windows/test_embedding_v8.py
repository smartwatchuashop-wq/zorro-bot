import hashlib
import math
import unittest
from unittest.mock import patch
import embedding_client_v8 as e
import index_embeddings_v8 as idx

class ProtocolTests(unittest.TestCase):
    def test_task(self):
        self.assertEqual(e.payload('годинник')['content']['parts'][0]['text'],'task: search result | query: годинник')
        self.assertEqual(e.payload('опис',title='модель')['content']['parts'][0]['text'],'title: модель | text: опис')
        self.assertEqual(e.payload('x')['outputDimensionality'],768)
    def test_vector(self):
        self.assertAlmostEqual(math.hypot(*__import__('json').loads(e.vector_literal([1.0]*768))),1,places=6)
        for x in ([1]*767,[0]*768,[float('nan')]*768,[True]*768):
            with self.assertRaises(ValueError):e.vector_literal(x)
    def test_dsn(self):
        ok='postgresql://rr_indexer_0123456789ab:p@'+idx.HOST+'/consultant'
        self.assertEqual(idx.check_dsn(ok).hostname,idx.HOST)
        for x in (ok.replace(idx.HOST,'evil.example'),ok.replace('/consultant','/other'),ok.replace('rr_indexer_0123456789ab','consultant_owner')):
            with self.assertRaises(ValueError):idx.check_dsn(x)
    def test_owner_snippet_and_pooler(self):
        base='postgresql://consultant_owner:secret@'+idx.HOST+'/consultant?sslmode=require'
        self.assertEqual(idx.check_dsn("psql '"+base+"'",owner=True).hostname,idx.HOST)
        pooled=base.replace("ep-cool-credit-bgzt7cqc.","ep-cool-credit-bgzt7cqc-pooler.")
        self.assertIn("pooler",idx.check_dsn(pooled,owner=True).hostname)
        for invalid in ("",base.replace("secret","********"),base.replace(idx.HOST,"evil.example")):
            with self.assertRaises(idx.SetupInputError):idx.check_dsn(invalid,owner=True)
    def test_key_formats(self):
        old="AIza"+"a"*35
        new="AQ."+"a"*46+"-_."
        self.assertEqual(e.normalize_api_key(new),new)
        self.assertEqual(e.normalize_api_key(old),old)
        self.assertEqual(e.normalize_api_key('"'+new+'"'),new)
        for v in ("postgresql://example.invalid/consultant","", "AQ.bad", "AQ."+("a"*25)+"\r\nX: 1"):
            with self.assertRaises(ValueError):e.normalize_api_key(v)
    def test_key_preflight(self):
        import io,json
        key="AQ."+"a"*50
        with patch('embedding_client_v8.urllib.request.build_opener') as maker:
            maker.return_value.open.return_value=io.BytesIO(json.dumps({"name":"models/"+e.MODEL,"supportedGenerationMethods":["embedContent"]}).encode())
            self.assertEqual(e.verify_api_key(key),key)
            req=maker.return_value.open.call_args.args[0]
            self.assertEqual(req.get_method(),"GET")
            self.assertEqual(req.get_header("X-goog-api-key"),key)
    def test_hash(self):
        self.assertEqual(idx.digest('abc'),hashlib.sha256(b'abc').hexdigest())
    def test_sql_guards(self):
        self.assertIn('s.content_hash=p.content_hash',idx.FETCH)
        self.assertIn('p.content_hash=%s',idx.WRITE)
        self.assertIn('p.search_document=%s',idx.WRITE)
        self.assertIn('ON CONFLICT(site_id,embedding_model)',idx.WRITE)
        self.assertNotIn('available=true',idx.FETCH.lower())
    def test_protocol_error_no_secret(self):
        from urllib.error import HTTPError
        with patch('embedding_client_v8.urllib.request.build_opener') as maker:
            maker.return_value.open.side_effect=HTTPError(e.ENDPOINT,429,'secret',{},None)
            with self.assertRaisesRegex(e.EmbeddingError,'Gemini HTTP 429') as cm:e.embed('key-not-for-logs','test')
            self.assertNotIn('secret',str(cm.exception))
    def test_no_duplicate_api_for_empty_pending(self):
        class C:
            def cursor(self):return self
            def __enter__(self):return self
            def __exit__(self,*x):pass
            def execute(self,*x):pass
            def fetchall(self):return []
        with patch('index_embeddings_v8.embed') as embed:
            self.assertEqual(idx.run(C(),'unused',20,12),0)
            embed.assert_not_called()
    def test_stale_before_api(self):
        class C:
            def cursor(self):return self
            def __enter__(self):return self
            def __exit__(self,*x):pass
            def execute(self,*x):pass
            def fetchall(self):return [('1','test','bad','0'*64)]
        with patch('index_embeddings_v8.embed') as embed:
            with self.assertRaises(ValueError):idx.run(C(),'unused',1,12)
            embed.assert_not_called()
if __name__=='__main__':unittest.main()
