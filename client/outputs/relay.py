"""Project subscription windows onto the strict phone protocol."""
import json
import subprocess
from datetime import datetime
from http.client import HTTPConnection, HTTPException

import quota
import costs
from quota_common import window_kind
from quota_wire import PATH, UPLOAD_SOCKET, valid_costs, valid_snapshot


def snapshot(results, collected_at):
    items = []
    data = {'collectedAt': collected_at, 'items': items}
    for key, rows in results.items():
        plugin = quota.PROVIDERS[key]
        if plugin.kind == 'spent':
            if len(rows) == 1 and valid_costs(rows[0].get('costs'), collected_at):
                data['costs'] = rows[0]['costs']
                data['budgetUSD'] = data['costs']['budgetUSD']
            elif key == 'openai_api':
                budget = costs.monthly_budget()
                if budget is not None:
                    data['budgetUSD'] = budget
            continue
        for sub in plugin.subscriptions:
            item = dict(id=sub.id, name=sub.name, color=sub.color, week=None,
                        resetAt=None, fiveHour=None, current=None)
            items.append((sub.order, item))
            for row in rows:
                if not sub.matches(row):
                    continue
                period = row.get('kind') or window_kind(row['label'])
                value = row['remaining_percent']
                if period == 'weekly':
                    item['week'] = value
                    if row.get('reset_at'):
                        item['resetAt'] = int(datetime.fromisoformat(row['reset_at']).timestamp())
                elif period == '5h':
                    item['fiveHour'] = value
                elif period == 'current':
                    item['current'] = value
    data['items'] = [item for _, item in sorted(items, key=lambda pair: pair[0])]
    return data


def legacy_payload(data):
    """The original relay accepts only the fixed budget. The app uses its local setting."""
    out = {k: v for k, v in data.items() if k != 'budgetUSD'}
    if 'costs' in out:
        out['costs'] = dict(out['costs'], budgetUSD=100)
    return out


def publish(host, port, data):
    if not valid_snapshot(data):
        raise ValueError('Invalid quota snapshot')
    # No environment proxies, DNS names or redirects.
    connection = HTTPConnection(host, port, timeout=10)
    try:
        connection.request('PUT', PATH, json.dumps(data, ensure_ascii=False).encode(), {'Content-Type': 'application/json'})
        status = connection.getresponse().status
        if status != 204:
            raise HTTPException(f'Upload returned {status}')
    finally:
        connection.close()


def publish_ssh(host, identity, data):
    if not valid_snapshot(data):
        raise ValueError('Invalid quota snapshot')
    # Only a fixed command crosses the remote shell. The snapshot goes over stdin.
    command = (f"/usr/bin/curl -q --noproxy '*' --unix-socket {UPLOAD_SOCKET} "
               "-fsS --max-time 10 -o /dev/null -w '%{http_code}' "
               f"-X PUT --data-binary @- http://localhost{PATH}")
    args = ['/usr/bin/ssh', '-T', '-a', '-x', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
            '-oUpdateHostKeys=no', '-oClearAllForwardings=yes', '-oConnectTimeout=8']
    if identity:
        args.extend(['-oIdentitiesOnly=yes', '-i', str(identity)])
    result = subprocess.run([*args, '--', host, command], input=json.dumps(data, ensure_ascii=False).encode(),
                            capture_output=True, timeout=25, check=True)
    if result.stdout.strip() != b'204':
        raise HTTPException('Unexpected SSH upload response')
