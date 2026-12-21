#!/usr/bin/python3
"""Collect a portable, versioned quota snapshot without choosing a destination."""
import fcntl
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from quota import SOURCES, TZ, QueryError, iso, query

STATE = Path.home() / 'Library/Application Support/QuotaCheck'
RETRYABLE = {'network', 'tls', 'timeout', 'page_incomplete'}


def check(provider):
    history = []
    for attempt in range(2):
        started = time.monotonic()
        try:
            rows = query(provider)
            error = None
        except QueryError as problem:
            rows = []
            error = str(problem)
        history.append({'at': iso(datetime.now(TZ)), 'elapsed_ms': round((time.monotonic() - started) * 1000),
                        'error_code': error})
        if error not in RETRYABLE or attempt:
            break
        time.sleep(3)
    return rows, history


def merge(provider, previous, rows, history, mode):
    source, kind = SOURCES[provider]
    error = history[-1]['error_code']
    attempted = history[-1]['at']
    status = 'ok'
    if error:
        status = error if error in ('timeout', 'chrome_in_use', 'command_failed') else 'unavailable'
        if previous.get('windows'):
            source = previous.get('source', source)
    return {
        'source': source, 'status': status, 'percent_kind': kind,
        'windows': rows or previous.get('windows', []),
        'collected_at': attempted if rows else previous.get('collected_at'),
        'collection': mode if rows else previous.get('collection'),
        'last_attempt_at': attempted, 'attempts': previous.get('attempts', 0) + len(history),
        'error_code': error, 'stale': bool(error and previous.get('windows')),
    }


def collect(*, now=None, providers=None, report=None, fallback=None, mode='manual', on_query=None):
    """Update selected providers in a v2 snapshot. The caller chooses when and where to save it."""
    now = now or datetime.now(TZ)
    report = {} if report is None else report
    fallback = fallback or {}
    providers = list(SOURCES) if providers is None else providers
    results = report.setdefault('results', {})
    with ThreadPoolExecutor(len(SOURCES)) as pool:
        jobs = {key: pool.submit(check, key) for key in providers}
        for key, job in jobs.items():
            rows, history = job.result()
            previous = results.get(key, {})
            if not previous and not rows:
                old = fallback.get(key, {})
                if old.get('status') == 'ok':
                    previous = {**old, 'attempts': 0}
            results[key] = merge(key, previous, rows, history, mode)
            if on_query:
                on_query(key, history)
    if 'openai_api' not in SOURCES:
        results.pop('openai_api', None)
    successful = sum(results.get(key, {}).get('status') == 'ok' for key in SOURCES)
    status = 'partial' if successful else 'unavailable'
    if successful == len(SOURCES):
        status = 'complete'
    collection = report.get('collection', 'manual') if mode == 'repair' else mode
    report.update(schema_version=2, date=now.date().isoformat(), timezone=TZ.key,
                  collected_at=iso(now), collection=collection, last_run=mode, status=status)
    return report


def encode(report):
    return (json.dumps(report, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def main():
    import argparse
    import sys
    argparse.ArgumentParser(description=__doc__).parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        report = collect()
    sys.stdout.buffer.write(encode(report))
    return int(report['status'] == 'unavailable')


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
