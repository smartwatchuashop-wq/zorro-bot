"""Linux scheduler adapter for the existing catalogue maintenance program.

Credentials are supplied interactively once, never on the command line.
The configuration lives outside the webroot in a private per-user directory.
No scheduler is installed by this module.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import warnings

KEYS = ('RR_SYNC_DATABASE_URL', 'RR_INDEX_DATABASE_URL',
        'RR_WOO_CONSUMER_KEY', 'RR_WOO_CONSUMER_SECRET', 'RR_GEMINI_API_KEY')
OPTIONAL = {'RR_STORE_PROFILE_JSON'}
MAX_CONFIG = 120000

def config_path():
    return Path.home() / '.rr-catalog-maintenance' / 'credentials.json'

def private_dir(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('configuration directory must be private and owned by this user')

def read_config(path):
    private_dir(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'r', encoding='utf-8') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > MAX_CONFIG):
            raise ValueError('configuration file must be private and owned by this user')
        config = json.loads(stream.read(MAX_CONFIG+1))
    if (not isinstance(config, dict) or not set(KEYS[:4]) <= config.keys()
            or set(config)-set(KEYS)-OPTIONAL or any(not isinstance(v,str) or not v.strip()
            or '\x00' in v for v in config.values())):
        raise ValueError('invalid configuration')
    return config

def setup(path, *, prompt=getpass.getpass):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    private_dir(path.parent)
    if path.exists() or path.is_symlink():
        raise ValueError('configuration already exists; it was not overwritten')
    data = {}
    for name in KEYS:
        value = prompt(name + (' (optional until indexing enabled)' if name == KEYS[-1] else '') + ': ').strip()
        if value:
            data[name] = value
        elif name != KEYS[-1]:
            raise ValueError('required credential missing')
    # Validate target format and store profile before storing credentials.
    from catalog_maintenance_v8 import database_target
    if database_target(data[KEYS[0]]) != database_target(data[KEYS[1]]):
        raise ValueError('database targets differ')
    from urllib.parse import urlsplit
    if urlsplit(data[KEYS[0]]).username == urlsplit(data[KEYS[1]]).username:
        raise ValueError('use separate sync and indexing roles')
    if KEYS[-1] in data:
        from embedding_windows.embedding_client_v8 import normalize_api_key
        data[KEYS[-1]] = normalize_api_key(data[KEYS[-1]])
    profile = os.environ.get('RR_STORE_PROFILE_JSON')
    if profile is not None:
        from rr_v7.store_profile import load_profile
        load_profile()
        data['RR_STORE_PROFILE_JSON'] = profile
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False)
    print('Private configuration saved. No sync was run.')

def command(mode, budget):
    if mode not in ('status','preview','apply') or type(budget) is not int or not 0 <= budget <= 100 or (budget and mode != 'apply'):
        raise ValueError('invalid scheduler mode or budget')
    script = Path(__file__).resolve().with_name('catalog_maintenance_v8.py')
    args = [sys.executable, str(script)]
    if mode == 'status':
        return args + ['--status']
    if mode == 'preview':
        return args + ['--auto']
    args += ['--auto', '--apply']
    if budget:
        args += ['--index-limit', str(budget), '--rpm', '20']
    return args

def run(mode, budget, path):
    data = read_config(path)
    if budget and KEYS[-1] not in data:
        raise ValueError('Gemini key not configured')
    env = {k:v for k,v in os.environ.items() if k not in set(KEYS)|OPTIONAL}
    env.update(data)
    return subprocess.run(command(mode,budget), env=env, cwd=Path(__file__).resolve().parent,
                          check=False).returncode

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('setup','status','preview','apply'), nargs='?', default='preview')
    parser.add_argument('--index-limit', type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.index_limit <= 100 or (args.index_limit and args.mode != 'apply'):
        parser.error('indexing requires apply and a budget of 1–100 requests')
    try:
        if args.mode == 'setup':
            if not sys.stdin.isatty():
                raise ValueError('interactive terminal required')
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                setup(config_path())
            return 0
        return run(args.mode, args.index_limit, config_path())
    except Exception as exc:
        print('Runner stopped safely:', type(exc).__name__, file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())
