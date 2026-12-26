import costs
from quota_common import QueryError
from quotacheck_interface import QuotaProvider


def openai_api():
    try:
        return [dict(label='OpenAI API', kind='monthly', unit='USD', costs=costs.read_costs())]
    except costs.CostsError as error:
        raise QueryError(str(error)) from None


def validate(rows, stamp):
    if len(rows) != 1 or rows[0].get('costs', {}).get('month') != costs.month(stamp):
        raise QueryError('costs_month')


PROVIDER = QuotaProvider(
    'openai_costs', 'spent', openai_api, (),
    enabled=lambda: any((costs.STATE / name).is_file() for name in ('task', 'scli')),
    private=True, validate=validate)
