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
