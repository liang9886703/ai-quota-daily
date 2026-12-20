"""Shared by the private client and server. No collector or macOS dependencies."""
from ipaddress import IPv4Address, IPv4Network

TAILNET = IPv4Network('100.64.0.0/10')
PATH = '/v1/quota'
PORT = 2587
UPLOAD_SOCKET = '/run/quotacheck/upload.sock'
IDS = ('codex', 'claude', 'grok', 'antigravity', 'web')


def tail_ip(value):
    address = IPv4Address(value)
    if address not in TAILNET or str(address) == '100.100.100.100':
        raise ValueError('Expected a Tailscale device IPv4 address')
    return str(address)


def valid_snapshot(data):
    def timestamp(n):
        return type(n) is int and 0 < n < 253402300800

    def percent(n):
        return n is None or (type(n) in (int, float) and 0 <= n <= 100)

    if (not isinstance(data, dict) or set(data) != {'collectedAt', 'items'}
            or not timestamp(data['collectedAt']) or not isinstance(data['items'], list)
            or len(data['items']) != len(IDS)):
        return False
    seen = set()
    for item in data['items']:
        if (not isinstance(item, dict) or set(item) != {'id', 'week', 'resetAt', 'fiveHour', 'current'}
                or item['id'] not in IDS or item['id'] in seen
                or not all(percent(item[k]) for k in ('week', 'fiveHour', 'current'))
                or (item['resetAt'] is not None and not timestamp(item['resetAt']))):
            return False
        seen.add(item['id'])
    return True
