from urllib.parse import urlsplit

HOST='rozumni-rechi.com.ua'

def safe_url(raw):
    value=str(raw or '')
    try:
        u=urlsplit(value)
        if u.scheme=='https' and u.hostname==HOST and u.port in (None,443) and not u.username and not u.password and not any(ord(c)<33 for c in value):
            return value
    except ValueError:
        pass
    return ''


# Verified against the published WooCommerce pages on 2026-12-31.
# No specific payment method, carrier, delivery date, warranty or return policy
# was published in those pages. Do not infer them from the supplier.
FAQ_TOPICS = frozenset(('order', 'payment', 'delivery', 'warranty', 'returns', 'about', 'contact'))
ORDER_LINK = {'name': 'Як оформити замовлення', 'url': 'https://rozumni-rechi.com.ua/how-to-order/'}
ABOUT_LINK = {'name': 'Про магазин', 'url': 'https://rozumni-rechi.com.ua/about-us/'}
CHECKOUT_LINK = {'name': 'Оформлення замовлення', 'url': 'https://rozumni-rechi.com.ua/checkout/'}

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
    lines, links = [], []
    if 'order' in topics:
        lines.append('Відкрийте сторінку обраного товару, додайте його до кошика, перевірте склад замовлення та перейдіть до оформлення. Заповніть необхідні поля на сайті, перевірте підсумок, доступні способи доставки й оплати, після чого підтвердьте замовлення. Детальніше: «Як оформити замовлення».')
        links.append(ORDER_LINK)
    if topics & {'payment','delivery'}:
        lines.append('Доступні способи доставки та оплати перевірте на сторінці «Оформлення замовлення» перед підтвердженням. У магазині «Розумні речі» наразі не маю підтверджених окремих умов щодо конкретного перевізника, терміну або способу оплати.')
        links.append(CHECKOUT_LINK)
    if topics & {'warranty','returns','contact'}:
        lines.append('Не маю підтверджених даних про запитані умови гарантії, повернення або контакти магазину «Розумні речі». Не хочу вводити вас в оману; ці умови потрібно уточнити перед покупкою.')
    if 'about' in topics:
        lines.append('«Розумні речі» — інтернет-магазин годинників, ремінців та аксесуарів. Детальніше: «Про магазин».')
        links.append(ABOUT_LINK)
    if not lines:
        lines.append('Умови доставки, оплати, гарантії та повернення потрібно звіряти з актуальними сторінками магазину «Розумні речі». Уточніть, будь ласка, що саме вас цікавить?')
    return '\n\n'.join(lines), [dict(link) for link in links]
