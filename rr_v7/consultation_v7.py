"""Zorro v7 consultation orchestrator.

Gemini function-calls a *plan* with multiple possible actions. Python validates
references, filters, stock, constraints and returns only verified product IDs.
The widget/API response is backwards-compatible with Zorro v6.
"""
from __future__ import annotations

import json
import logging
from .store_profile import PROFILE
import re
from typing import Any

from .buyer_profile import clean_profile, merge_profile, retrieval_context
from .store import FAQ_TOPICS, store_answer, safe_url, faq_topics_from_text
from .evidence_v7 import eligible, full_facts, rank_candidates, choose_ids

LOG = logging.getLogger('rr.v7.consultation')
from .quality_telemetry import add as measure
ALLOWED = {'search', 'compare', 'recommend', 'describe', 'store_info', 'clarify'}


def planning_tools():
    return [{'functionDeclarations': [{
        'name': 'plan_consultation',
        'description': 'Plan one or more actions for a Ukrainian online store. No SQL. State only new or changed customer requirements.',
        'parameters': {'type': 'OBJECT', 'properties': {
            'actions': {'type': 'ARRAY', 'items': {'type': 'STRING', 'enum': sorted(ALLOWED)},
                        'description': 'All actions necessary, e.g. compare+recommend or compare+search. Keep original order of buyer request.'},
            'mode': {'type': 'STRING', 'enum': ['new', 'refine']},
            'filters_delta': {'type': 'OBJECT', 'properties': {
                'category': {'type': 'STRING'}, 'max_price': {'type': 'INTEGER'}, 'min_price': {'type': 'INTEGER'},
                'brand': {'type': 'STRING'}, 'sku': {'type': 'STRING'}, 'strap': {'type': 'STRING'},
                'exclude_leather': {'type': 'BOOLEAN'}, 'calling': {'type': 'BOOLEAN'},
                'mechanism': {'type': 'STRING'}, 'sim': {'type': 'BOOLEAN'},
                'keywords': {'type': 'ARRAY', 'items': {'type': 'STRING'}},
                'remove_filters': {'type': 'ARRAY', 'items': {'type': 'STRING'}}
            }},
            'search_query': {'type': 'STRING', 'description': 'Semantic purpose and style from buyer, retaining previous goal when refining'},
            'relative_price': {'type': 'STRING', 'enum': ['none','cheaper','dearer'],
                               'description': 'Use for a relative price request compared with shown products, with no explicit new amount.'},
            'new_alternatives': {'type': 'BOOLEAN', 'description': 'True if buyer wants previously unshown other models'},
            'profile_update': {'type': 'OBJECT', 'properties': {
                'goal': {'type': 'STRING'}, 'reset': {'type': 'BOOLEAN'},
                'reject_ids': {'type': 'ARRAY', 'items': {'type': 'STRING'}},
                'changes': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
                    'feature': {'type': 'STRING'},
                    'status': {'type': 'STRING', 'enum': ['must','prefer','avoid','indifferent','remove']}
                }, 'required': ['feature','status']}}
            }},
            'use_opened_product': {'type': 'BOOLEAN', 'description': 'True only if the buyer refers to the product page currently open, rather than earlier recommendations.'},
            'store_topics': {'type': 'ARRAY', 'items': {'type': 'STRING', 'enum': sorted(FAQ_TOPICS)}, 'description': 'Topics asked about the shop, including order instructions.'},
            'positions': {'type': 'ARRAY', 'items': {'type': 'INTEGER'}},
            'ids': {'type': 'ARRAY', 'items': {'type': 'STRING'}},
            'clarification': {'type': 'STRING', 'description': 'Ask exactly one question only when a key reference or requirement is missing.'}
        }, 'required': ['actions', 'mode']}
    }]}]


PLANNER = (
    f"You are the planning brain of {PROFILE.name}, a Ukrainian online store selling {PROFILE.niche}. "
    'Call plan_consultation once, with ALL necessary actions. Python executes actions, not you. '
    'Classify intent from meaning, not isolated keywords. Actions can combine compare, recommend and search. '
    'Compare means describe VERIFIED differences between multiple previously shown models; recommend means pick a winner '
    'with a reason. If buyer says "which of those is better and why", choose BOTH compare and recommend. '
    'Never arbitrarily pick one model when buyer asks about two or three. '
    'Use ids / positions only for products that were previously shown. If the buyer asks about the product page currently open, set use_opened_product=true. '
    'When comparing both of the only two previously shown models, omit positions/ids or include BOTH. '
    'For collective references such as them, both or these models, never select just one. '
    'If 3 were shown and user asks "these two" without identifying which two, ask clarification, do NOT guess. '
    'Do not ask for details user already supplied. When buyer changes a requirement, include filters_delta and profile_update. '
    'For "compass is not important" set indifferent, NOT avoid. For "without compass" set avoid. '
    'For explicit required feature, use must. For an optional wish, prefer. '
    'Represent an occasion such as hiking or gift in goal, not as a falsely verified feature. '
    'New unrelated shopping intent => mode new, reset old context. Otherwise refine. '
    'Use store_info with store_topics for store ordering instructions, delivery, returns, payment, warranty, contacts or about the shop. Store_info can combine with search, compare or recommend; retain shopping state. Do not hallucinate store policies. '
    'If buyer explicitly requests other models in addition to comparing, actions compare+search. '
    'Respect price/budget, gender/category, brand, negative requirements. '
    'For objective verifiable mandatory feature use must, for subjective goals like sturdy or beautiful use prefer or goal. '
    'For structured fields category, brand, price, strap, calling, SIM and mechanism, use filters_delta ONLY; do not duplicate the same mandatory condition in profile_update.changes. '
    'When buyer asks for cheaper/dearer without saying a new amount, set relative_price accordingly. '
    'If they ask for different products than last suggestions, set new_alternatives true. '
    'Do not put earlier constraints into filters_delta unless changed this turn. '
    'No invented product IDs, stock claims or characteristics.'
)


def _model_call(message: str, history: list[dict], state: dict, shown: list[dict], current_title: str | None):
    from . import main
    context = {'latest_message': message, 'dialogue': history[-8:],
               'current_filters': state['filters'], 'buyer_profile': state['buyer_profile'],
               'previous_shown': [full_facts(p) for p in shown[:5]],
               'last_search_intent': state['search_intent'], 'opened_product': current_title}
    response = main.gemini([{'role': 'user', 'parts': [{'text': json.dumps(context, ensure_ascii=False)}]}],
                            PLANNER, planning_tools())
    for part in main.model_parts(response):
        call = part.get('functionCall')
        if isinstance(call, dict) and call.get('name') == 'plan_consultation':
            return call.get('args') or {}
    raise ValueError('Missing plan_consultation function call')


def _fallback_plan(text: str, shown: list[dict]) -> dict:
    """Safe reduced service if Gemini tool call fails; not a keyword-based intelligence system."""
    if shown:
        return {'actions': ['clarify'], 'mode': 'refine',
                'clarification': 'Зараз не вдалося точно зрозуміти запит. Можете коротко уточнити, що саме хочете порівняти або змінити?'}
    return {'actions': ['clarify'], 'mode': 'new',
            'clarification': 'Підкажіть, для кого обираємо товар і що для вас найважливіше?'}


def _validated_plan(plan: Any) -> dict:
    plan = plan if isinstance(plan, dict) else {}
    acts = plan.get('actions', [])
    actions = list(dict.fromkeys(x for x in acts if isinstance(x,str) and x in ALLOWED))[:4] if isinstance(acts,list) else []
    return {'actions': actions or ['clarify'],
            'mode': 'new' if plan.get('mode') == 'new' else 'refine',
            'filters_delta': plan.get('filters_delta') if isinstance(plan.get('filters_delta'), dict) else {},
            'search_query': str(plan.get('search_query') or '')[:240],
            'relative_price': plan.get('relative_price') if plan.get('relative_price') in ('cheaper','dearer') else 'none',
            'new_alternatives': plan.get('new_alternatives') is True,
            'profile_update': plan.get('profile_update') if isinstance(plan.get('profile_update'), dict) else {},
            'use_opened_product': plan.get('use_opened_product') is True,
            'store_topics': [x for x in plan.get('store_topics', []) if isinstance(x,str) and x in FAQ_TOPICS] if isinstance(plan.get('store_topics'), list) else [],
            'positions': plan.get('positions') if isinstance(plan.get('positions'), list) else [],
            'ids': plan.get('ids') if isinstance(plan.get('ids'), list) else [],
            'clarification': str(plan.get('clarification') or '')[:240]}


def resolve_references(plan: dict, shown: list[dict], message: str) -> tuple[list[dict], bool]:
    """Only resolve from actual products served to browser in preceding turn."""
    by_id = {str(p['site_id']): p for p in shown}
    selected = []
    for i in plan['positions'][:6]:
        if type(i) is int and 1 <= i <= len(shown):
            p = shown[i-1]
            if p not in selected:
                selected.append(p)
    for value in plan['ids'][:6]:
        sid = str(value)
        if sid in by_id and by_id[sid] not in selected:
            selected.append(by_id[sid])
    if not selected:
        # Names supplied by buyer can be resolved from actual displayed rows.
        mentioned = [p for p in shown if len(str(p.get('name') or '')) > 4
                     and str(p['name']).casefold() in message.casefold()]
        selected = mentioned or shown[:]
    words = message.casefold()
    count_two = bool(re.search(r'\b(двох|дві|два|обидв[аі]|обох|обома)\b', words))
    explicit_names = sum(bool(str(p.get('name') or '').strip() and str(p['name']).casefold() in words) for p in shown)
    explicit_numbers = bool(re.search(r'\b(перш\w*|друг\w*|трет\w*|[123]\s*(?:і|та|&|з|зі|й|,|/|-)\s*[123])\b', words))
    collective = count_two or bool(re.search(r'\b(їх|ними|них|обидві|обидва|між собою|ці моделі|ці годинники|ці товари|усі|всі|усіх|всіх)\b', words))
    compare = 'compare' in plan['actions']
    # A planner can mistakenly emit a single ID even when both displayed products
    # are the only possible referents. Repair collective references without
    # inventing IDs or widening an explicit reference to a different model.
    if compare and len(shown) == 2 and collective and not explicit_names and not explicit_numbers:
        selected = shown[:]
    # Gemini must not guess which two if three were offered and buyer gave no reference.
    ambiguous = (len(shown) > 2 and count_two and explicit_names < 2 and not explicit_numbers)
    return selected[:3], ambiguous


def _rerank(query: str, candidates: list[dict], state: dict, message: str) -> list[dict]:
    from . import main
    # MODEL IS NEVER ASKED TO SEARCH ALL PRODUCTS. Only a short trusted pool.
    if not candidates:
        return []
    request = {'query': message, 'purpose': state['buyer_profile'].get('goal',''),
               'preferences': state['buyer_profile']['preferences'],
               'current_filters': state['filters'],
               'candidates': [full_facts(p) for p in candidates[:24]]}
    system = (
        f"You are ranking previously retrieved products for {PROFILE.name}. "
        'Choose 1-3 real IDs from the supplied candidate list, best meeting buyer priorities. '
        'All candidates have already passed strict price and feature validation in Python. '
        'Treat incomplete information as unknown. Do not infer impact resistance, comfort, quality or waterproofing '
        'from casing material, appearance or ATM. Select variety only when relevant. '
        'Return ONLY JSON {"selected_ids":["id1","id2","id3"]}. '
        'Never invent identifiers or use knowledge of products outside supplied candidate list.'
    )
    try:
        response = main.gemini([{'role': 'user', 'parts': [{'text': json.dumps(request, ensure_ascii=False)}]}],
                               system, json_mode=True)
        raw = ''.join(x.get('text','') for x in main.model_parts(response))
        selected_ids = choose_ids(json.loads(raw).get('selected_ids'), candidates, 3)
        index = {str(p['site_id']):p for p in candidates}
        selected = [index[k] for k in selected_ids]
        return selected or candidates[:3]
    except Exception as ex:
        LOG.warning('Rerank fallback: %s', type(ex).__name__)
        measure('rerank_fallbacks')
        return candidates[:3]


def _safe_fallback(action: str, products: list[dict], message: str, filters: dict, profile: dict) -> str:
    from . import main
    if action == 'compare':
        return main.compare_text(products, message, {**filters,'buyer_profile':profile})
    if action == 'recommend':
        return main.personal_recommendation(products,message,{**filters,'buyer_profile':profile})
    if action == 'describe' and products:
        return main.describe_text(products[0],message,{**filters,'buyer_profile':profile})
    return 'Підібрав доступні моделі під ваші вимоги. Їхні ціни й характеристики показані в картках нижче.'


def _combined_fallback(products: list[dict], message: str, filters: dict, profile: dict) -> str:
    """One catalog-grounded comparison and conditional recommendation, no extra model calls."""
    from . import main
    ordered = sorted(products, key=lambda p: float(p['price']))
    rows = []
    for p in products:
        facts = main.facts_for_customer(p, filters, ['Функції','Матеріал ремінця','Скло'], 2)
        # Keep one sentence per product, using complete short facts rather than
        # cutting an attribute in the middle of a word.
        cleaned = []
        for fact in facts:
            if len(fact.split(' — ',1)[-1]) >= 100:
                boundary = fact.rfind(',')
                if boundary > 24:
                    fact = fact[:boundary] + ' тощо'
                else:
                    fact = fact.rsplit(' ',1)[0] + '…'
            cleaned.append(fact)
        rows.append(f"{p['name']} — {float(p['price']):g} ₴" + (': ' + '; '.join(cleaned) if cleaned else '') + '.')
    low, high = ordered[0], ordered[-1]
    if float(low['price']) < float(high['price']):
        diff = float(high['price']) - float(low['price'])
        rows.append(f"Якщо головне — економія, оберіть {low['name']}: він дешевший за {high['name']} на {diff:g} ₴. Якщо важливіші функції, варто орієнтуватися на наведені характеристики.")
    else:
        rows.append('Ціни однакові, тому раджу обирати за підтвердженими характеристиками, а не припускати, що одна модель краща за іншу.')
    return '\n\n'.join(rows) + '\n\nЩо для вас важливіше: ціна чи конкретна функція?'


def _respond(action: str, message: str, products: list[dict], filters: dict, profile: dict, history: list[dict]):
    from . import main
    purpose = {'search':'search', 'compare':'compare', 'recommend':'recommend', 'describe':'describe',
               'compare_recommend':'compare_and_recommend'}[action]
    return main.sales_reply(purpose, message, products, filters, history,
            lambda: _combined_fallback(products,message,filters,profile) if action=='compare_recommend' else _safe_fallback(action,products,message,filters,profile), profile)


def run(data) -> dict:
    from . import main
    measure('chat_requests')
    current = data.state if isinstance(data.state, dict) else {}
    state = {'filters': current.get('filters') if isinstance(current.get('filters'),dict) else {},
             'product_ids': [str(x)[:64] for x in current.get('product_ids', [])[:5]] if isinstance(current.get('product_ids'),list) else [],
             'search_intent': str(current.get('search_intent') or '')[:350],
             'buyer_profile': clean_profile(current.get('buyer_profile'))}
    message = data.message.strip()[:2000]
    history = [{'role': m.role, 'content': re.sub(r'<[^>]*>', ' ', m.content)[:450]}
               for m in data.history[-10:] if m.role in ('user','assistant')]
    shown = main.get_ids(state['product_ids'])
    try:
        plan = _validated_plan(_model_call(message, history, state, shown, data.current_product))
    except Exception as ex:
        LOG.warning('Planner unavailable: %s',type(ex).__name__)
        measure('planner_fallbacks')
        plan = _validated_plan(_fallback_plan(message, shown))
    actions = plan['actions']
    if 'store_info' in actions and not any(a in actions for a in ('search','compare','recommend','describe')):
        reply, links = store_answer(message,plan['store_topics'])
        measure('store_info')
        answer = {'reply':reply,'products':[],'product_links':links,'state':state}
        if 'order' in set(plan['store_topics']) | set(faq_topics_from_text(message)):
            referenced, ambiguous = resolve_references(plan, shown, message)
            if plan['use_opened_product'] and data.current_product:
                p = main.find_current_product(data.current_product)
                referenced = [p] if p else []
            explicitly_named = len(referenced)==1 and str(referenced[0].get('name') or '').casefold() in message.casefold()
            explicitly_positioned = bool(re.search(r'\b(перш\w*|друг\w*|трет\w*)\b',message.casefold()))
            if not ambiguous and len(referenced)==1 and len(shown)==len(state['product_ids']) and (
                    len(shown)==1 or explicitly_named or explicitly_positioned or (plan['use_opened_product'] and data.current_product)):
                p = referenced[0]
                if safe_url(p.get('url')):
                    answer['checkout'] = {'url':safe_url(p['url'])}
                    answer['product_links'].append({'name':p['name'],'url':safe_url(p['url'])})
        return answer
    if plan['mode'] == 'new' and shown and (any(a in actions for a in ('compare','recommend','describe')) or 'search' not in actions):
        # A mistaken 'new' action may not discard the reference set under comparison.
        plan['mode'] = 'refine'
    if plan['mode'] == 'new':
        state['filters'] = {}
        state['search_intent'] = ''
        shown = []
        state['product_ids'] = []
    delta = dict(plan['filters_delta'])
    delta['mode'] = plan['mode']
    filters = main.merge_filter_state(state['filters'],delta,message)
    # Relative price refers to the verified rows the buyer saw, not a guessed amount.
    if shown and plan['relative_price'] != 'none' and not any(k in delta for k in ('min_price','max_price')):
        prices = [int(float(p['price'])) for p in shown if float(p.get('price') or 0) > 0]
        if prices:
            if plan['relative_price'] == 'cheaper':
                ceiling = min(prices) - 1
                if ceiling > 0:
                    filters['max_price'] = min(ceiling, int(filters.get('max_price') or ceiling))
            elif plan['relative_price'] == 'dearer':
                floor = max(prices) + 1
                filters['min_price'] = max(floor, int(filters.get('min_price') or floor))
    state['filters'] = filters
    state['buyer_profile'] = merge_profile(state['buyer_profile'],plan['profile_update'],
                new_topic=(plan['mode']=='new'),
                previously_shown=[str(p['site_id']) for p in shown])

    if 'clarify' in actions and not any(a in actions for a in ('search','compare','describe','recommend')):
        measure('clarifications')
        return {'reply':plan['clarification'] or 'Що для вас найважливіше під час вибору товару?',
                'products':[], 'state':state}

    response_parts = []
    verified_links = []
    if 'store_info' in actions:
        reply, links = store_answer(message,plan['store_topics'])
        response_parts.append(reply)
        verified_links.extend(links)
        measure('store_info')
    shown_new = []
    previous_actions = [x for x in actions if x in ('compare','recommend','describe')]
    use_current = bool(data.current_product and 'describe' in previous_actions and not ({'compare','recommend'} & set(previous_actions)) and
        (plan['use_opened_product'] or re.search(r'на (?:цій|відкритій) сторінці|товар на сторінці|відкрит\w* товар',message.casefold())))
    if previous_actions and not use_current and state['product_ids'] and len(shown) != len(state['product_ids']):
        return {'reply':'Одна з раніше показаних моделей більше не доступна. Уточніть, будь ласка, яку модель шукаємо, або підберімо нові варіанти.', 'products':[], 'state':state}
    if previous_actions:
        if use_current:
            p = main.find_current_product(data.current_product)
            referenced, ambiguity = ([p] if p else []), False
            if p:
                state['product_ids'] = [str(p['site_id'])]
                # Previous search constraints may refer to a different product.
                state['filters'] = {}
                state['search_intent'] = str(p['name'])[:350]
                filters = state['filters']
        else:
            referenced, ambiguity = resolve_references(plan,shown,message)
        if ambiguity:
            measure('clarifications')
            listed = '; '.join('%d — %s' % (i+1,p['name']) for i,p in enumerate(shown))
            return {'reply':'Ви згадали дві моделі, але раніше ми розглядали три. Які саме дві порівняти? '+listed,
                    'products':[],'state':state}
        if not referenced and not use_current and 'describe' in previous_actions and data.current_product:
            p = main.find_current_product(data.current_product)
            referenced = [p] if p else []
        if not referenced:
            return {'reply':'Уточніть, будь ласка, які саме моделі з показаних порівняти або оцінити.',
                    'products':[],'state':state}
        verified_links.extend({'name':p['name'],'url':safe_url(p.get('url'))} for p in referenced if safe_url(p.get('url')))
        if 'compare' in previous_actions:
            measure('comparisons')
        if 'recommend' in previous_actions:
            measure('recommendations')
        if 'compare' in previous_actions and 'recommend' in previous_actions:
            if len(referenced) < 2:
                return {'reply':'Щоб порівняти моделі, назвіть хоча б дві.', 'products':[],'state':state}
            response_parts.append(_respond('compare_recommend',message,referenced,filters,state['buyer_profile'],history))
        elif 'compare' in previous_actions:
            if len(referenced)<2:
                return {'reply':'Які саме дві моделі хочете порівняти?', 'products':[],'state':state}
            response_parts.append(_respond('compare',message,referenced,filters,state['buyer_profile'],history))
        elif 'recommend' in previous_actions:
            response_parts.append(_respond('recommend',message,referenced,filters,state['buyer_profile'],history))
        elif 'describe' in previous_actions:
            response_parts.append(_respond('describe',message,referenced[:1],filters,state['buyer_profile'],history))

    if 'search' in actions:
        measure('searches')
        proposed_query = plan['search_query'].strip()
        prior = state['search_intent']
        query = (proposed_query or ((prior + ' ' + message).strip() if plan['mode']=='refine' and prior else message))[:400]
        context = retrieval_context(state['buyer_profile'])
        keywords = filters.get('keywords') or []
        query = (query + ' ' + context + ' ' + ' '.join(str(k) for k in keywords[:4]))[:470]
        pool = main.shortlist(filters, query, 80)
        exclusions = set(state['buyer_profile']['rejected_ids'])
        if plan['new_alternatives'] or any(a in actions for a in ('compare','recommend')):
            exclusions.update(str(p['site_id']) for p in shown)
        pool = [p for p in pool if str(p['site_id']) not in exclusions]
        pool = rank_candidates(pool, state['buyer_profile'], query, 24)
        if not pool:
            measure('no_results')
            response_parts.append('Не знайшов товарів, які одночасно мають підтверджені потрібні характеристики й відповідають бюджету. Яку з вимог можемо змінити?')
            state['search_intent'] = (proposed_query or query)[:350]
        else:
            shown_new = _rerank(query,pool,state,message)
            response_parts.append(_respond('search', message, shown_new, filters,state['buyer_profile'],history))
            state['product_ids'] = [str(p['site_id']) for p in shown_new]
            state['search_intent'] = (proposed_query or query)[:350]

    reply = '\n\n'.join(p for p in response_parts if p)
    if not reply:
        reply = plan['clarification'] or 'Уточніть, будь ласка, що саме хочете знайти або порівняти.'
    return {'reply':reply[:1400], 'products':[main.render_product(p) for p in shown_new], 'product_links':verified_links, 'state':state}

