import json, tempfile
import quota_common as common
from quota_common import QueryError, classify, run, remaining
from quotacheck_interface import QuotaProvider, Subscription


def grok():
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        data = json.loads(run(common.BIN / 'grok', 'usage', '--json', '--leader-socket', tmp + '/q.sock'))
    if data['status'] != 'ok':
        raise QueryError(classify(str(data)))
    period = data['period'].replace('weekly', '每周')
    return [remaining(f"{data['plan']} · {period}", data)]


PROVIDER = QuotaProvider(
    'grok_usage', 'remaining', grok,
    (Subscription('grok', 'Grok', '#232323', order=30),), binary='grok')
