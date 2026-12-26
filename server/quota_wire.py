"""Shared by the private client and server. No collector or macOS dependencies."""
import re
from datetime import datetime, timezone
from ipaddress import IPv4Address, IPv4Network

TAILNET = IPv4Network('100.64.0.0/10')
PATH = '/v1/quota'
PORT = 2587
UPLOAD_SOCKET = '/run/quotacheck/upload.sock'
MAX_ITEMS = 24


def tail_ip(value):
    address = IPv4Address(value)
    if address not in TAILNET or str(address) == '100.100.100.100':
        raise ValueError('Expected a Tailscale device IPv4 address')
    return str(address)


def valid_budget(value):
    return type(value) is int and 1 <= value <= 999999


def valid_costs(costs, collected_at):
    if not isinstance(costs, dict) or set(costs) != {'asOf', 'month', 'spentUSD', 'budgetUSD'}:
        return False
    stamp = costs['asOf']
    return (type(stamp) is int and 0 < stamp <= collected_at
            and valid_budget(costs['budgetUSD'])
            and isinstance(costs['spentUSD'], str)
            and re.fullmatch(r'-?[0-9]{1,12}(?:\.[0-9]{1,18})?', costs['spentUSD']) is not None
            and costs['month'] == datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m')
            == datetime.fromtimestamp(collected_at, timezone.utc).strftime('%Y-%m'))


def valid_snapshot(data):
    def timestamp(n):
        return type(n) is int and 0 < n < 253402300800

    def percent(n):
        return n is None or (type(n) in (int, float) and 0 <= n <= 100)

    if (not isinstance(data, dict) or set(data) - {'costs', 'budgetUSD'} != {'collectedAt', 'items'}
            or not timestamp(data['collectedAt']) or not isinstance(data['items'], list)
            or len(data['items']) > MAX_ITEMS):
        return False
    if 'costs' in data and not valid_costs(data['costs'], data['collectedAt']):
        return False
    if 'budgetUSD' in data and (not valid_budget(data['budgetUSD']) or
                                ('costs' in data and data['costs']['budgetUSD'] != data['budgetUSD'])):
        return False
    seen = set()
    for item in data['items']:
        if (not isinstance(item, dict) or set(item) - {'name', 'color'} != {'id', 'week', 'resetAt', 'fiveHour', 'current'}
                or not isinstance(item['id'], str) or not re.fullmatch('[a-z][a-z0-9_-]{0,31}', item['id'])
                or item['id'] in seen
                or ('name' in item and (not isinstance(item['name'], str)
                    or not re.fullmatch(r'[\w ./+-]{1,24}', item['name'])))
                or ('color' in item and (not isinstance(item['color'], str)
                    or not re.fullmatch('#[0-9a-fA-F]{6}', item['color'])))
                or not all(percent(item[k]) for k in ('week', 'fiveHour', 'current'))
                or (item['resetAt'] is not None and not timestamp(item['resetAt']))):
            return False
        seen.add(item['id'])
    return True
