import json
import quota_common as common
from quota_common import QueryError, classify, run, window
from quotacheck_interface import QuotaProvider, Subscription


def antigravity():
    data = json.loads(run(common.BIN / 'agy', 'usage', '--json'))
    rows = []
    for line in data['response'].splitlines():
        if '\t' not in line:
            raise QueryError(classify(line))
        name, period, value, when = line.split('\t')
        name = name.replace(' Models', '').replace('Claude and GPT models', 'Claude/GPT')
        period = period.replace('Weekly Limit Remaining', '每周').replace('Five Hour Limit Remaining', '5 小时')
        rows.append(window(f'{name} · {period}', value.strip().removesuffix('%'), 'remaining', when))
    return rows


PROVIDER = QuotaProvider(
    'agy_usage', 'remaining', antigravity,
    (Subscription('claude', 'Claude/GPT', '#d97757', 'Claude/GPT', 20),
     Subscription('antigravity', 'Antigravity', '#18ae73', 'Gemini', 40)), binary='agy')
