"""Server-to-server request authentication; no secrets in widget or model context."""
import hashlib
import hmac
import re
import time

HEX = re.compile(r'^[a-f0-9]{64}$')
NONCE = re.compile(r'^[a-f0-9]{32}$')
MAX_BODY = 49152
MAX_MESSAGE = 2000


def signature(secret: str, timestamp: str, nonce: str, client: str, body: bytes, path="/api/chat") -> str:
    payload = '\n'.join(('POST', path, timestamp, nonce, client, hashlib.sha256(body).hexdigest()))
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def authenticate(secret, headers, body, now=None, path="/api/chat"):
    if not secret or len(secret.encode()) < 32 or len(body) > MAX_BODY:
        return None
    ts, nonce, client, sig = [headers.get(k, '') for k in ('x-rr-time','x-rr-nonce','x-rr-client','x-rr-signature')]
    if not re.fullmatch(r'[0-9]{1,12}', ts) or not NONCE.fullmatch(nonce) or not HEX.fullmatch(client) or not HEX.fullmatch(sig):
        return None
    if abs((time.time() if now is None else now) - int(ts)) > 60:
        return None
    if not hmac.compare_digest(sig, signature(secret, ts, nonce, client, body, path)):
        return None
    return client, nonce

# Conservative, best-effort detection, not a complete PII classifier. Block instead of forwarding.
PRIVATE_PATTERNS = (
    re.compile(r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b', re.I),
    re.compile(r'(?<!\d)(?:\+?\d[\s().-]*){9,19}(?!\d)'),
    re.compile(r'\b(?:cvv|cvc|пароль|password|пін-код|pin code|номер картки|номер паспорта|ідентифікаційний код)\b', re.I),
    re.compile(r'\b(?:моя адреса|моя адрес|мій телефон|мій номер|my address|my phone|паспорт|рнокпп)\b', re.I),
)


def contains_private_data(text):
    return any(p.search(text) for p in PRIVATE_PATTERNS)


def reserve_db(conn, client, nonce, limits, now=None):
    """Atomic shared quota across workers, replay protection and bounded nonce retention.
    Caller uses a dedicated writer connection; no plaintext IP/user messages retained.
    Daily fixed windows (UTC), fixed minute window; reserve BEFORE AI call.
    """
    now = int(time.time() if now is None else now)
    counters = [('global-day', now//86400, limits['global_day']),
                ('client-day:'+client, now//86400, limits['client_day']),
                ('client-minute:'+client, now//60, limits['client_minute'])]
    class QuotaRejected(Exception):
        pass
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute('INSERT INTO rr_ai.request_nonce(nonce, expires_at) VALUES (%s,to_timestamp(%s)) ON CONFLICT DO NOTHING RETURNING nonce', (nonce, now+180))
                if not cur.fetchone():
                    raise QuotaRejected()
                # Reject over-limit clients before touching the global daily allowance.
                for key, window, cap in counters[1:] + counters[:1]:
                    cur.execute('''INSERT INTO rr_ai.request_quota(scope, window_id, used, expires_at)
                        VALUES (%s,%s,1,to_timestamp(%s)) ON CONFLICT(scope,window_id) DO UPDATE
                        SET used=rr_ai.request_quota.used+1 WHERE rr_ai.request_quota.used < %s RETURNING used''',
                        (key,window,now+(172800 if 'day' in key else 180),cap))
                    if not cur.fetchone():
                        raise QuotaRejected()
        return True
    except QuotaRejected:
        # The transaction rolls back all quota updates on rejection.
        return False
