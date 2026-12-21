"""Shared by the private client and server. No collector or macOS dependencies."""
from datetime import date, datetime, timedelta, timezone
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


def valid_grant(grant, collected_at):
    if not isinstance(grant, dict) or set(grant) != {'remainingCents', 'totalCents', 'received', 'expires'}:
        return False
    left, total = grant['remainingCents'], grant['totalCents']
    if not (type(left) is int and type(total) is int and 0 <= left <= total <= 99999999999 and total):
        return False
    try:
        start, end = (date.fromisoformat(grant[k]) for k in ('received', 'expires'))
        day = datetime.fromtimestamp(collected_at, timezone(timedelta(hours=8))).date()
        return (start <= day <= end and start.isoformat() == grant['received']
                and end.isoformat() == grant['expires'])
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def valid_snapshot(data):
    def timestamp(n):
        return type(n) is int and 0 < n < 253402300800

    def percent(n):
        return n is None or (type(n) in (int, float) and 0 <= n <= 100)

    if (not isinstance(data, dict) or set(data) - {'grant'} != {'collectedAt', 'items'}
            or not timestamp(data['collectedAt']) or not isinstance(data['items'], list)
            or len(data['items']) != len(IDS)):
        return False
    if 'grant' in data and not valid_grant(data['grant'], data['collectedAt']):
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
