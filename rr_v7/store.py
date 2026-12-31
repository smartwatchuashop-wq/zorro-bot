from .store_profile import PROFILE, TOPICS as FAQ_TOPICS

HOST=PROFILE.host

def safe_url(raw):
    return PROFILE.safe_url(raw)


def faq_topics_from_text(message):
    """Supplement the planner for unambiguous topics; do not guess policies."""
    import re
    q = message.casefold()
    patterns = {
        'order': r'оформ\w*.{0,25}замов|як\s+(?:мені\s+)?(?:купити|замовити)|кошик',
        'payment': r'оплат|передплат|накладен\w*\s+плат',
        'delivery': r'достав|відправ|нова\s+пошта|укрпошт',
        'warranty': r'гарант',
        'returns': r'поверне|поверну|поверта|обмін',
        'about': r'про\s+(?:вас|магазин)|що\s+за\s+магазин',
        'contact': r'контакт|зв.?яза|телефон\s+магазин',
    }
    return [name for name, pattern in patterns.items() if re.search(pattern,q)]

def store_answer(message, topics=()):
    topics = set(t for t in topics if t in FAQ_TOPICS) | set(faq_topics_from_text(message))
    lines, links, missing = [], [], []
    for topic in ('order','payment','delivery','warranty','returns','contact','about'):
        if topic not in topics:
            continue
        entry=PROFILE.faq.get(topic)
        if not entry:
            missing.append(topic)
            continue
        if entry['text'] not in lines:
            lines.append(entry['text'])
        if entry.get('path'):
            link={'name':entry['label'],'url':PROFILE.origin+entry['path']}
            if safe_url(link['url']) and link not in links:
                links.append(link)
    if missing:
        lines.append(f'Не маю підтверджених даних про запитані умови магазину «{PROFILE.name}». Не хочу вводити вас в оману; ці умови потрібно уточнити перед покупкою.')
    if not lines:
        lines.append(f'Уточніть, будь ласка, що саме вас цікавить про магазин «{PROFILE.name}»?')
    return '\n\n'.join(lines), links
