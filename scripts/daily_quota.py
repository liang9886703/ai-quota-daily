#!/usr/bin/python3
"""Daily and manual checks share the same per-user lock and Drive outbox."""
import fcntl
import json
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from quota import SOURCES, TZ, QueryError, iso, query, window


RETRYABLE = {'network', 'tls', 'timeout', 'page_incomplete'}
SLOTS = 4


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + path.name + '.', delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def read_report(state, day):
    for folder in ('pending', 'submitted-to-drive'):
        path = state / folder / f'quotacheck-{day}.json'
        if path.exists():
            report = json.loads(path.read_bytes())
            if report['date'] != day.isoformat() or report['schema_version'] not in (1, 2):
                raise ValueError('Unexpected quota snapshot date or version')
            return report
    return {}


def migrate(report, start):
    if report.get('schema_version') != 1:
        return
    timestamp = report['collected_at']
    observed = datetime.fromisoformat(timestamp).astimezone(TZ)
    if report['collection'] == 'scheduled':
        report['last_scheduled_slot'] = max(0, min(SLOTS - 1, (observed.hour * 60 + observed.minute - start) // 15))
    for item in report['results'].values():
        item['windows'] = [window(row['label'], row['percent'], item['percent_kind'],
                                  row.get('resets_at_text'), observed) for row in item['windows']]
        item.update(collected_at=timestamp if item['windows'] else None,
                    collection=report['collection'] if item['windows'] else None,
                    last_attempt_at=timestamp, attempts=1, stale=False,
                    error_code=None if item['status'] == 'ok' else 'unknown')
    report['schema_version'] = 2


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


def record(log, **event):
    with log.open('a', encoding='utf-8') as output:
        print(json.dumps({'time': iso(datetime.now(TZ)), **event}, ensure_ascii=False), file=output)


def collect(state, report, providers, now, mode, log):
    results = report.setdefault('results', {})
    yesterday = read_report(state, now.date() - timedelta(days=1)) if not results else {}
    migrate(yesterday, 0)
    with ThreadPoolExecutor(4) as pool:
        jobs = {key: pool.submit(check, key) for key in providers}
        for key, job in jobs.items():
            rows, history = job.result()
            previous = results.get(key, {})
            if not previous and not rows:
                old = yesterday.get('results', {}).get(key, {})
                if old.get('status') == 'ok':
                    previous = {**old, 'attempts': 0}
            results[key] = merge(key, previous, rows, history, mode)
            record(log, event='query', provider=key, mode=mode, attempts=history)
    successful = sum(item['status'] == 'ok' for item in results.values())
    status = 'partial' if successful else 'unavailable'
    if successful == len(SOURCES):
        status = 'complete'
    collection = report.get('collection', 'manual') if mode == 'repair' else mode
    report.update(schema_version=2, date=now.date().isoformat(), timezone=TZ.key,
                  collected_at=iso(now), collection=collection, last_run=mode, status=status)
    return report


def submit(state, destination, log):
    failed = False
    for path in sorted((state / 'pending').glob('quotacheck-*.json')):
        try:
            target = destination / path.name
            content = path.read_bytes()
            atomic_write(target, content)
            if target.read_bytes() != content:
                raise OSError('Drive staging readback failed')
            path.replace(state / 'submitted-to-drive' / path.name)
        except OSError as error:
            record(log, event='drive_pending', file=path.name, errno=error.errno)
            failed = True
        else:
            record(log, event='submitted_to_drive', file=path.name)
    return int(failed)


def tick(config, state, now):
    day = now.date()
    logs = state / 'logs'
    for folder in (logs, state / 'pending', state / 'submitted-to-drive'):
        folder.mkdir(exist_ok=True)
    for path in logs.glob('????-??-??.jsonl'):
        if path.stem < (day - timedelta(days=29)).isoformat():
            path.unlink(missing_ok=True)
    log = logs / f'{day}.jsonl'
    start = config['hour'] * 60 + config['minute']
    slot = min(SLOTS - 1, (now.hour * 60 + now.minute - start) // 15)
    report = read_report(state, day)
    migrate(report, start)
    previous_slot = report.get('last_scheduled_slot', -1)
    manual = state / 'run-now'
    repair = state / 'retry-failed'
    mode = 'scheduled'
    if manual.exists():
        mode = 'manual'
    elif repair.exists():
        mode = 'repair'

    due = slot > previous_slot
    providers = []
    if mode == 'manual' or (mode == 'scheduled' and due and previous_slot < 0):
        providers = list(SOURCES)
    elif mode == 'repair' or due:
        providers = [key for key in SOURCES if report.get('results', {}).get(key, {}).get('status') != 'ok']

    if providers:
        collect(state, report, providers, now, mode, log)
        if mode == 'scheduled':
            report['last_scheduled_slot'] = slot
        elif mode == 'repair' and previous_slot >= 0:
            report['last_scheduled_slot'] = max(slot, previous_slot)
        pending = state / 'pending' / f'quotacheck-{day}.json'
        atomic_write(pending, (json.dumps(report, ensure_ascii=False, indent=2) + '\n').encode())
        record(log, event='snapshot', mode=mode, status=report['status'], slot=slot)
    if mode == 'manual':
        manual.unlink(missing_ok=True)
    elif mode == 'repair':
        repair.unlink(missing_ok=True)
    return submit(state, Path(config['drive_folder']), log)


def run(config_path):
    state = config_path.parent
    with (state / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        config = json.loads(config_path.read_bytes())
        return tick(config, state, datetime.now(TZ))


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(run(Path(sys.argv[1])))
