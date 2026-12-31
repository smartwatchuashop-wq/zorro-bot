"""Build a merchant's widget and public configuration without changing V7 code.

Usage: python configure_client_v7.py profile.json new-output-directory
No credentials are read/generated; no network calls and no deployment.
"""
import argparse
import json
from pathlib import Path
import re
from rr_v7.store_profile import validate_profile

ROOT=Path(__file__).resolve().parent
MARKER=r'/\* RR_PROFILE_BEGIN \*/.*?/\* RR_PROFILE_END \*/'


def render_widget(profile, template):
    # JSON is inserted in a script element, not interpolated into HTML or JS.
    # Escape HTML delimiters and JS line terminators (default ensure_ascii).
    public=json.dumps(profile.public_widget(),ensure_ascii=True,separators=(',',':'))
    public=public.replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    replacement='/* RR_PROFILE_BEGIN */\nwindow.RR_V7_STORE_PROFILE = '+public+';\n/* RR_PROFILE_END */'
    output,count=re.subn(MARKER,lambda _:replacement,template,flags=re.S)
    if count!=1:
        raise ValueError('widget template marker missing or duplicated')
    return output


def build(raw, directory):
    profile=validate_profile(raw)
    # This tool creates a new-merchant package, not a migration of the live shop.
    from rr_v7.store_profile import DEFAULT
    if profile.shop_id==DEFAULT['shop_id'] and profile.origin==DEFAULT['origin']:
        raise ValueError('existing store: use migration workflow, not bootstrap')
    widget=render_widget(profile,(ROOT/'wordpress/rr-v7-widget.html').read_text())
    proxy=(ROOT/'wordpress/rr-v7-proxy.php').read_text()
    bootstrap=(ROOT/'migrations/bootstrap_new_client_v7.sql').read_text()
    marker='-- RR_SHOP_IDENTITY_INSERT'
    if bootstrap.count(marker)!=1:
        raise ValueError('bootstrap marker missing or duplicated')
    # Both values are strictly restricted to ASCII hostname and slug by validator.
    identity="INSERT INTO rr_ai.shop_identity(shop_id,origin) VALUES ('"+profile.shop_id+"','"+profile.origin+"');"
    bootstrap=bootstrap.replace(marker,identity)
    # Never overwrite an existing merchant's package.
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=False)
    (directory/'widget.html').write_text(widget,encoding='utf-8')
    (directory/'proxy.php').write_text(proxy,encoding='utf-8')
    (directory/'bootstrap_NEW_DATABASE_ONLY.sql').write_text(bootstrap,encoding='utf-8')
    (directory/'RR_STORE_PROFILE_JSON.txt').write_text(json.dumps(raw,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    (directory/'wp-config.example.txt').write_text(
        "define('RR_AI_STORE_ORIGIN', '"+profile.origin+"');\n"
        "define('RR_AI_SERVER_URL', 'https://YOUR-SEPARATE-SERVICE.onrender.com');\n"
        "define('RR_AI_PROXY_SECRET', 'REPLACE_WITH_UNIQUE_PRIVATE_SECRET');\n"
        "define('RR_AI_CALLBACK_ENABLED', false);\n",encoding='utf-8')
    return directory


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    build(json.loads(args.profile.read_text(encoding='utf-8')), args.output)
    print('Client package ready; no network or deployment performed.')


if __name__=='__main__':
    main()
