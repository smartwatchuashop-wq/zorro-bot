"""Private signed API for WordPress proxy; deliberately no orders, CRM writes or stored chat history."""
import asyncio
import json
import os
import re
import threading
from decimal import Decimal
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from . import catalog, model, security

app=FastAPI(title='Rozumni Rechi AI',docs_url=None,redoc_url=None,openapi_url=None)
SLOTS=threading.BoundedSemaphore(3)


def connect(name, readonly=False):
    import psycopg
    dsn=os.environ.get(name,'')
    if not dsn:raise RuntimeError('database not configured')
    c=psycopg.connect(dsn,connect_timeout=4,options='-c statement_timeout=5000 -c lock_timeout=1500')
    if readonly:c.read_only=True
    return c


def bounded_env(name,default,ceiling):
    try:return max(1,min(ceiling,int(os.environ.get(name,default))))
    except ValueError:return default


def reserve(client,nonce):
    limits={'global_day':bounded_env('RR_GLOBAL_DAY',300,10000), 'client_day':bounded_env('RR_CLIENT_DAY',40,1000), 'client_minute':bounded_env('RR_CLIENT_MINUTE',6,30)}
    with connect('RR_QUOTA_DATABASE_URL') as c:
        return security.reserve_db(c,client,nonce,limits)


def reply(text, products=None):return {'reply':text,'products':products or []}


def handle(message):
    if security.contains_private_data(message):
        return reply('Не надсилайте телефон, адресу, паролі чи платіжні дані в чат. Для замовлення скористайтеся захищеною сторінкою магазину.')
    try: intent,query,max_price=model.plan(message)
    except Exception: intent,query,max_price='search',message[:160],None
    explicit=re.search(r'\bдо\s*(\d[\d ]{0,8})\s*(?:грн|₴|гривень)',message,re.I)
    if explicit:max_price=int(explicit.group(1).replace(' ',''))
    if intent=='greeting':return reply('Вітаю! Я допоможу вибрати товар. Що шукаєте?')
    if intent=='store_info':return reply('Умови магазину уточнюйте у розділах доставки та оплати. Не буду вигадувати неперевірені умови.')
    if intent=='clarify' or not query or security.contains_private_data(query):return reply('Який товар шукаєте та які характеристики для вас важливі?')
    try: v,version=model.embedding(query)
    except Exception:v,version=None,None
    with connect('RR_READ_DATABASE_URL',readonly=True) as c:
        rows=catalog.search(c,query,v,max_price=max_price,model=version)
    products=[]
    for p in rows[:3]:
        url=catalog.safe_url(p['url'])
        if not url:continue
        products.append({'id':p['site_id'],'name':catalog.clean(p['name']),'sku':catalog.clean(p['sku'],80),'price':str(p['price']),
            'url':url,'image':catalog.safe_url(p['image']),'attributes':[{"name":catalog.clean(k,100),"value":catalog.clean(v,180)} for k,v in list(p['attributes'].items())[:5]]})
    if not products:return reply('Не знайшов підтверджені пропозиції. Уточніть назву або бюджет.')
    return reply('Знайшов потенційно відповідні товари. Ціни та характеристики — за каталогом магазину; наявність перед оплатою уточнюється у магазині.',products)


def response(payload,status=200):
    headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}
    if status==429:headers['Retry-After']='60'
    return JSONResponse(payload,status_code=status,headers=headers)


@app.get('/health')
def health():return response({'status':'ok'})


@app.post('/api/chat')
async def chat(request:Request):
    if request.headers.get('content-type','').split(';')[0].lower()!='application/json':return response({'error':'invalid request'},415)
    # Cheap early check prevents unsigned traffic occupying an AI slot.
    if not all(request.headers.get(k) for k in ('x-rr-time','x-rr-nonce','x-rr-client','x-rr-signature')):return response({'error':'unauthorized'},401)
    try:
        body=bytearray()
        async with asyncio.timeout(4):
            async for chunk in request.stream():
                if len(body)+len(chunk)>security.MAX_BODY:return response({'error':'request too large'},413)
                body.extend(chunk)
    except TimeoutError:return response({'error':'request timeout'},408)
    except Exception:return response({'error':'invalid request'},400)
    if not SLOTS.acquire(blocking=False):return response({'error':'busy'},429)
    try:
        data=bytes(body)
        auth=security.authenticate(os.environ.get('RR_PROXY_SECRET',''),request.headers,data)
        if not auth:return response({'error':'unauthorized'},401)
        try:
            obj=json.loads(data)
            if not isinstance(obj,dict) or set(obj)!={'message'} or not isinstance(obj['message'],str):raise ValueError()
            message=obj['message'].strip()
            if not 1<=len(message)<=security.MAX_MESSAGE:raise ValueError()
        except (ValueError,UnicodeError):return response({'error':'invalid request'},400)
        try:
            if not await run_in_threadpool(reserve,*auth):return response({'error':'rate limit or replay'},429)
            return response(await run_in_threadpool(handle,message))
        except Exception:
            # Do not log exception bodies, connection strings, customer or model text.
            return response({'error':'temporarily unavailable'},503)
    finally:SLOTS.release()
