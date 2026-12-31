"""Signed server-side gateway for the preserved V7 consultation engine."""
import asyncio
import hmac
import json
import os
import threading

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from . import main, security

from .store_profile import PROFILE, verify_database_identity
app=FastAPI(title=PROFILE.assistant_name+' V7',docs_url=None,redoc_url=None,openapi_url=None)
SLOTS=threading.BoundedSemaphore(3)

def env_limit(name,default,ceiling):
    try: return max(1,min(ceiling,int(os.getenv(name,str(default)))))
    except ValueError: return default

def reserve(client,nonce):
    import psycopg
    limits=dict(global_day=env_limit('RR_GLOBAL_DAY',300,10000),
                client_day=env_limit('RR_CLIENT_DAY',40,1000),
                client_minute=env_limit('RR_CLIENT_MINUTE',6,30))
    with psycopg.connect(os.environ['RR_QUOTA_DATABASE_URL'],connect_timeout=5,options='-c statement_timeout=5000 -c lock_timeout=1500') as conn:
        verify_database_identity(conn)
        return security.reserve_db(conn,client,nonce,limits)

def response(payload,status=200):
    headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}
    if status==429: headers['Retry-After']='60'
    return JSONResponse(payload,status_code=status,headers=headers)

def clean_state(raw):
    """Never trust client-provided history/state as instructions or SQL."""
    if not isinstance(raw,dict): return {}
    filters=raw.get('filters',{})
    # Run prior values through the original filter validator; no arbitrary dict values.
    filters=main.merge_filter_state({},filters if isinstance(filters,dict) else {},'')
    ids=raw.get('product_ids',[])
    import re
    ids=[str(x) for x in ids[:5] if isinstance(x,(int,str)) and re.fullmatch(r'[\w-]{1,64}',str(x))] if isinstance(ids,list) else []
    return {'filters':filters,'product_ids':ids,'search_intent':str(raw.get('search_intent') or '')[:350],
            'buyer_profile':main.clean_profile(raw.get('buyer_profile'))}

def validate_chat(obj):
    if not isinstance(obj,dict) or not set(obj)<= {'message','history','state','current_product'}:
        raise ValueError('invalid fields')
    msg=obj.get('message')
    if not isinstance(msg,str) or not 1<=len(msg.strip())<=security.MAX_MESSAGE:
        raise ValueError('invalid message')
    hist=obj.get('history',[])
    if not isinstance(hist,list): raise ValueError('invalid history')
    history=[]
    for item in hist[-10:]:
        if not isinstance(item,dict) or item.get('role') not in ('user','assistant') or not isinstance(item.get('content'),str):
            raise ValueError('invalid history')
        history.append({'role':item['role'],'content':item['content'][:450]})
    current=obj.get('current_product')
    if current is not None and not isinstance(current,str): raise ValueError('invalid current product')
    state=clean_state(obj.get('state'))
    data=main.ChatIn(message=msg.strip(),history=history,state=state,current_product=current[:220] if current else None)
    # Do not forward obvious personal details in any text channel to Gemini.
    # Inspect values before JSON encoding so numbers in different fields are not concatenated.
    def strings(value):
        if isinstance(value,str): yield value
        elif isinstance(value,dict):
            for v in value.values(): yield from strings(v)
        elif isinstance(value,list):
            for v in value: yield from strings(v)
    if any(security.contains_private_data(v) for v in strings(data.model_dump())):
        return None
    return data

def execute_chat(data):
    token=main.GENERATION_BUDGET.set(env_limit('RR_MODEL_CALLS_PER_CHAT',4,5))
    try: return main.chat_controller(data)
    finally: main.GENERATION_BUDGET.reset(token)

async def signed_request(request,path):
    if request.headers.get('content-type','').split(';')[0].lower()!='application/json':
        return response({'error':'invalid request'},415)
    if not all(request.headers.get(k) for k in ('x-rr-time','x-rr-nonce','x-rr-client','x-rr-signature')):
        return response({'error':'unauthorized'},401)
    body=bytearray()
    try:
        async with asyncio.timeout(4):
            async for chunk in request.stream():
                if len(body)+len(chunk)>security.MAX_BODY: return response({'error':'request too large'},413)
                body.extend(chunk)
    except TimeoutError: return response({'error':'request timeout'},408)
    except Exception: return response({'error':'invalid request'},400)
    auth=security.authenticate(os.getenv('RR_PROXY_SECRET',''),request.headers,bytes(body),path=path)
    if not auth: return response({'error':'unauthorized'},401)
    try: obj=json.loads(body)
    except (ValueError,UnicodeError): return response({'error':'invalid request'},400)
    return auth,obj

@app.post('/api/chat')
async def chat(request:Request):
    parsed=await signed_request(request,'/api/chat')
    if isinstance(parsed,JSONResponse):return parsed
    auth,obj=parsed
    try: data=validate_chat(obj)
    except (ValueError,TypeError,ValidationError):return response({'error':'invalid request'},400)
    if data is None:
        return response({'reply':'Не надсилайте особисті чи платіжні дані в чат. Скористайтеся захищеною сторінкою магазину.','products':[],'state':{}})
    if not SLOTS.acquire(blocking=False):return response({'error':'busy'},429)
    try:
        if not await run_in_threadpool(reserve,*auth):return response({'error':'rate limit or replay'},429)
        return response(await run_in_threadpool(execute_chat,data))
    except Exception:return response({'error':'temporarily unavailable'},503)
    finally:SLOTS.release()

@app.post('/api/callback')
async def callback(request:Request):
    parsed=await signed_request(request,'/api/callback')
    if isinstance(parsed,JSONResponse):return parsed
    auth,obj=parsed
    if not isinstance(obj,dict) or set(obj)!={'phone','consent'} or obj.get('consent') is not True or not isinstance(obj.get('phone'),str) or len(obj['phone'])>22:
        return response({'error':'explicit callback consent required'},400)
    if not SLOTS.acquire(blocking=False):return response({'error':'busy'},429)
    try:
        if not await run_in_threadpool(reserve,*auth):return response({'error':'rate limit or replay'},429)
        return response(await run_in_threadpool(main.callback,main.CallbackIn(phone=obj['phone'])))
    except Exception:return response({'error':'temporarily unavailable'},503)
    finally:SLOTS.release()

@app.get('/')
@app.get('/health')
def health():return response(main.root())

def admin(request):
    token=os.getenv('RR_STATUS_TOKEN','')
    return len(token)>=32 and hmac.compare_digest(token,request.headers.get('x-rr-status-token',''))
@app.get('/api/catalog-status')
def catalog_status(request:Request):
    if not admin(request):return response({'error':'unauthorized'},401)
    try:return response(main.catalog_status())
    except Exception:return response({'error':'temporarily unavailable'},503)
@app.get('/api/quality-status')
def quality_status(request:Request):
    if not admin(request):return response({'error':'unauthorized'},401)
    return response(main.quality_status())
