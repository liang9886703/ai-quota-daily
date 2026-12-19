"""Collect and publish independently of the daily archive, every five minutes."""
import argparse
import fcntl
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import quota
from daily_quota import check
from quota_wire import IDS, PATH, PORT, tail_ip, valid_snapshot

STATE = Path.home() / 'Library/Application Support/QuotaCheck/Daily'
INTERVAL = 300


def snapshot(results, collected_at):
    items = {key: dict(id=key, week=None, resetAt=None, fiveHour=None, current=None)
             for key in IDS}
    for provider, windows in results.items():
        for w in windows:
            group, _, period = w['label'].rpartition(' · ')
            key = provider
            if provider == 'antigravity':
                key = {'Claude/GPT': 'claude', 'Gemini': 'antigravity'}.get(group)
            elif provider == 'gemini_web':
                key = 'web'
            if key not in items:
                continue
            item = items[key]
            value = w['remaining_percent']
            if period.lower() in ('每周', '每周限额', 'weekly limit', 'weekly'):
                item['week'] = value
                if w.get('reset_at'):
                    item['resetAt'] = int(datetime.fromisoformat(w['reset_at']).timestamp())
            elif period.lower() in ('5 小时', '5小时', '5 hours', '5 hour'):
                item['fiveHour'] = value
            elif key == 'web' and period.lower() in ('当前用量', 'current usage'):
                item['current'] = value
    return {'collectedAt': collected_at, 'items': list(items.values())}


def collect(state):
    with (state / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        with ThreadPoolExecutor(len(quota.SOURCES)) as pool:
            rows = {k: result[0] for k, result in zip(quota.SOURCES, pool.map(check, quota.SOURCES))}
        return snapshot(rows, int(time.time()))


def publish(host, port, data):
    if not valid_snapshot(data):
        raise ValueError('Invalid quota snapshot')
    # No environment proxies, DNS names or redirects.
    connection = HTTPConnection(host, port, timeout=10)
    try:
        connection.request('PUT', PATH, json.dumps(data).encode(), {'Content-Type': 'application/json'})
        status = connection.getresponse().status
        if status != 204:
            raise HTTPException(f'Upload returned {status}')
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True, type=tail_ip)
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('Invalid port')
    if not all((quota.BIN / name).is_file() for name in ('agy', 'grok')):
        quota.BIN = STATE / 'runtime/bin'
    STATE.mkdir(parents=True, exist_ok=True)
    while True:
        start = time.monotonic()
        try:
            data = collect(STATE)
            if data is not None:
                publish(args.server, args.port, data)
            print('uploaded' if data else 'busy, skipped', flush=True)
        except (OSError, HTTPException, ValueError) as error:
            print('live quota failed:', type(error).__name__, flush=True)
            if args.once:
                return 1
        if args.once:
            return 0 if data else 2
        time.sleep(max(0, INTERVAL - (time.monotonic() - start)))


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
