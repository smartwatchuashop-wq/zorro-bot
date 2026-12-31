"""Deployment-local shop configuration, never selected by an incoming chat.

One deployment and one database per merchant. Only public merchant information
belongs here. Credentials remain separate environment variables.
"""
from dataclasses import dataclass
from types import MappingProxyType
from urllib.parse import urlsplit
import json
import os
import re

TOPICS = frozenset(('order','payment','delivery','warranty','returns','about','contact'))
DEFAULT = {
    'shop_id':'rozumni-rechi',
    'name':'Розумні речі',
    'origin':'https://rozumni-rechi.com.ua',
    'niche':'годинники, ремінці та аксесуари',
    'catalog_kind':'watches',
    'currency':'UAH',
    'locale':'uk-UA',
    'sku_prefixes':['BT'],
    'categories':{
        'men':'Чоловічі годинники','women':'Жіночі годинники','kids':'Дитячі годинники',
        'smart':'Смарт годинники','sport':'Спортивні годинники','unisex':'Унісекс годинники',
        'straps':'Ремінці','accessories':'Аксесуари'},
    'category_aliases':{},
    'quick_questions':['Чоловічі годинники до 2000 грн','Жіночі годинники',
                       'Смартгодинники з дзвінками','Дитячі годинники'],
    'faq':{
        'order':{'text':'Відкрийте сторінку обраного товару, додайте його до кошика, перевірте склад замовлення та перейдіть до оформлення. Заповніть необхідні поля на сайті, перевірте підсумок, доступні способи доставки й оплати, після чого підтвердьте замовлення. Детальніше: «Як оформити замовлення».',
                 'label':'Як оформити замовлення','path':'/how-to-order/'},
        'about':{'text':'«Розумні речі» — інтернет-магазин годинників, ремінців та аксесуарів. Детальніше: «Про магазин».',
                 'label':'Про магазин','path':'/about-us/'},
    },
    'checkout_path':'/checkout/',
    'theme':{'accent':'#7b2cbf','accent_end':'#a855f7','button':'#141414','accent_text':'#65249e'},
}
# The storefront checkout is verified; specific carrier/payment details aren't.
for _topic in ('payment','delivery'):
    DEFAULT['faq'][_topic]={'text':'Доступні способи доставки та оплати перевірте на сторінці «Оформлення замовлення» перед підтвердженням. У магазині «Розумні речі» наразі не маю підтверджених окремих умов щодо конкретного перевізника, терміну або способу оплати.',
                            'label':'Оформлення замовлення','path':'/checkout/'}


def _string(value, max_len=200):
    if (not isinstance(value,str) or not value.strip() or len(value)>max_len
            or any(ord(c)<32 or ord(c)==127 for c in value)):
        raise ValueError('invalid profile text')
    return value.strip()


def _origin(value):
    value=_string(value)
    # Exact HTTPS public DNS host, no port, path, query, auth or fragment.
    u=urlsplit(value)
    if (u.scheme!='https' or not u.hostname or value!='https://'+u.hostname
            or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',u.hostname)):
        raise ValueError('invalid store origin')
    return value


def _path(value):
    value=_string(value,500)
    # Local absolute path only: forbid browser-normalization tricks and external URLs.
    if (not value.startswith('/') or value.startswith('//') or '\\' in value or '%' in value
            or any(c.isspace() for c in value) or '?' in value or '#' in value
            or any(segment in ('.','..') for segment in value.split('/'))):
        raise ValueError('invalid local path')
    return value


@dataclass(frozen=True)
class ShopProfile:
    shop_id: str
    name: str
    origin: str
    niche: str
    catalog_kind: str
    currency: str
    locale: str
    sku_prefixes: tuple
    categories: object
    category_aliases: object
    quick_questions: tuple
    faq: object
    checkout_path: str
    theme: object

    @property
    def host(self):
        return urlsplit(self.origin).hostname

    @property
    def assistant_name(self):
        return self.name+' AI'

    def safe_url(self, raw):
        value=str(raw or '')
        try:
            u=urlsplit(value)
            if (len(value)<=2048 and u.scheme=='https' and u.hostname==self.host and u.port in (None,443)
                    and u.username is None and u.password is None and '\\' not in value
                    and not any(ord(c)<33 or ord(c)==127 for c in value)):
                return value
        except ValueError:
            pass
        return ''

    def sku_pattern(self):
        return r'(?i)\b(?:'+'|'.join(re.escape(x) for x in self.sku_prefixes)+r')-[0-9]+\b' if self.sku_prefixes else r'(?!)'

    def exact_sku(self, value):
        return bool(re.fullmatch(self.sku_pattern(),value))

    def public_widget(self):
        return dict(shop_id=self.shop_id, name=self.name, origin=self.origin,
                    kind=self.catalog_kind, suggestions=list(self.quick_questions),theme=dict(self.theme))


def validate_profile(raw):
    if not isinstance(raw,dict) or set(raw)!=set(DEFAULT):
        raise ValueError('profile fields must match schema')
    shop_id=_string(raw['shop_id'],50)
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',shop_id):
        raise ValueError('invalid shop id')
    if raw['locale']!='uk-UA' or raw['currency']!='UAH':
        raise ValueError('only Ukrainian/UAH is supported in V7')
    if raw['catalog_kind'] not in ('watches','general'):
        raise ValueError('invalid catalog kind')
    origin=_origin(raw['origin'])
    prefixes=raw['sku_prefixes']
    if not isinstance(prefixes,list) or len(prefixes)>20 or any(not isinstance(x,str) or not re.fullmatch(r'[A-Z0-9]{1,16}',x) for x in prefixes):
        raise ValueError('invalid SKU prefixes')
    cats=raw['categories']
    if not isinstance(cats,dict) or len(cats)>100 or any(not isinstance(k,str) or not re.fullmatch(r'[a-z0-9_]{1,40}',k) for k in cats):
        raise ValueError('invalid categories')
    cats={k:_string(v,150) for k,v in cats.items()}
    aliases=raw['category_aliases']
    if not isinstance(aliases,dict) or not set(aliases)<=set(cats):
        raise ValueError('invalid category aliases')
    def strings(value,limit,chars):
        if not isinstance(value,list) or len(value)>limit:
            raise ValueError('invalid text list')
        return tuple(_string(x,chars) for x in value)
    aliases={k:strings(v,30,100) for k,v in aliases.items()}
    faq=raw['faq']
    if not isinstance(faq,dict) or not set(faq)<=TOPICS:
        raise ValueError('invalid FAQ')
    entries={}
    for topic,entry in faq.items():
        if not isinstance(entry,dict) or set(entry) not in ({'text'},{'text','label','path'}):
            raise ValueError('invalid FAQ entry')
        val={'text':_string(entry['text'],1600)}
        if 'path' in entry:
            val.update(label=_string(entry['label'],120),path=_path(entry['path']))
        entries[topic]=MappingProxyType(val)
    theme=raw['theme']
    if (not isinstance(theme,dict) or set(theme)!=set(DEFAULT['theme']) or
            any(not isinstance(v,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',v) for v in theme.values())):
        raise ValueError('invalid theme')
    return ShopProfile(shop_id,_string(raw['name'],80),origin,_string(raw['niche'],200),
                       raw['catalog_kind'],raw['currency'],raw['locale'],tuple(prefixes),
                       MappingProxyType(cats),MappingProxyType(aliases),strings(raw['quick_questions'],8,120),
                       MappingProxyType(entries),_path(raw['checkout_path']) if raw['checkout_path'] else '',MappingProxyType(dict(theme)))


def load_profile():
    source=os.environ.get('RR_STORE_PROFILE_JSON')
    # Missing config preserves the existing V7 deployment. Explicit bad config
    # fails at startup rather than accidentally selecting another merchant.
    if source is None:
        return validate_profile(DEFAULT)
    try:
        if not source or len(source)>100000:
            raise ValueError('invalid profile length')
        return validate_profile(json.loads(source))
    except (ValueError,TypeError,KeyError):
        raise RuntimeError('Invalid RR_STORE_PROFILE_JSON') from None


PROFILE=load_profile()

def verify_database_identity(conn, profile=None):
    """New merchants require an identity marker on EACH runtime connection.
    The original already-deployed store retains its legacy schema until migration.
    No incoming request can select a merchant; credentials and identity are
    deployment-local.
    """
    profile=profile or PROFILE
    if profile.shop_id==DEFAULT['shop_id'] and profile.origin==DEFAULT['origin']:
        return
    with conn.cursor() as cur:
        cur.execute("SELECT shop_id,origin FROM rr_ai.shop_identity WHERE singleton")
        row=cur.fetchone()
    if row is None or tuple(row)!=(profile.shop_id,profile.origin):
        raise RuntimeError("Database shop identity mismatch")
