"""Load explicitly configured local plugins and expose the v2 query API."""
import json
import re
from importlib import import_module
from pathlib import Path

from quota_common import BIN, QueryError, TZ, classify, iso, parse_reset, window
from quotacheck_interface import QuotaProvider

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'config.json' if ROOT.name == 'runtime' else ROOT.parent / 'providers.json'


def load_providers(path):
    keys = json.loads(path.read_bytes())['providers']
    if not isinstance(keys, list):
        raise ValueError('Expected a list of providers')
    providers = {}
    ids = set()
    for key in keys:
        if not isinstance(key, str) or not re.fullmatch('[a-z][a-z0-9_]*', key) or key in providers:
            raise ValueError('Invalid or duplicate provider')
        plugin = import_module('providers.quotacheck_' + key).PROVIDER
        if not isinstance(plugin, QuotaProvider):
            raise TypeError('Invalid provider')
        for sub in plugin.subscriptions:
            if sub.id in ids:
                raise ValueError('Duplicate subscription id')
            ids.add(sub.id)
        providers[key] = plugin
    if len(ids) > 24:
        raise ValueError('At most 24 subscriptions fit in the relay payload')
    return providers


PROVIDERS = load_providers(CONFIG)
SOURCES = {key: (p.source, p.kind) for key, p in PROVIDERS.items() if p.enabled()}


def binaries():
    return [p.binary for k, p in PROVIDERS.items() if k in SOURCES and p.binary]


def find_codex():
    from providers.quotacheck_codex import find_codex as locate
    return locate()


def query(provider):
    try:
        rows = PROVIDERS[provider].collect()
        if not rows:
            raise QueryError('parse_error')
        return rows
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError):
        raise QueryError('parse_error') from None
    except OSError:
        raise QueryError('command_failed') from None
