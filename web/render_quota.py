#!/usr/bin/env python3
"""Render one local QuotaCheck JSON snapshot with the supplied HTML widget template."""
import argparse
import json
import os
import re
import tempfile
from decimal import Decimal, localcontext
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


BEIJING = timezone(timedelta(hours=8))
MARKER = '__QUOTA_SNAPSHOT__'
# Stable fallback order for equal or unknown weekly reset times.
CARDS = (
    ('codex', 'codex', 'Codex', '官方 CLI'),
    ('antigravity', 'claude', 'Claude/GPT', 'Antigravity'),
    ('grok', 'grok', 'Grok', 'Grok CLI'),
    ('antigravity', 'gemini', 'Gemini', 'Antigravity'),
    ('gemini_web', 'web', 'Gemini Web', '网页版'),
)


def local_time(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('时间戳必须带时区')
    return stamp.astimezone(BEIJING)


def reading(window, kind):
    left = window.get('remaining_percent')
    if left is None:
        if kind not in ('remaining', 'used'):
            raise ValueError('缺少有效的 percent_kind')
        raw = window['percent']
        if type(raw) not in (int, float):
            raise ValueError('额度必须是数字')
        left = 100 - raw if kind == 'used' else raw
    if type(left) not in (int, float) or not 0 <= left <= 100:
        raise ValueError('额度必须在 0 到 100 之间')
    reset = window.get('resets_at_text') or ''
    if window.get('reset_at'):
        reset = local_time(window['reset_at']).strftime('%m/%d %H:%M')
    # Only display dates and clocks, never arbitrary page text or account data.
    elif not re.fullmatch(r'(?:\d{1,2}[-月/]\d{1,2}日?\s*)?\d{1,2}[:：]\d{2}', reset):
        reset = ''
    return {'left': round(left, 4), 'reset': reset}


def countdown(seconds):
    if seconds <= 0:
        return '待刷新'
    days, hours = divmod(int(seconds // 3600), 24)
    if not days:
        return f'{hours}h' if hours else '<1h'
    return f'{days}d {hours}h' if hours else f'{days}d'


def budget_row(costs):
    """Only the live client passes its validated, private wire summary."""
    with localcontext() as ctx:
        ctx.prec = 42
        spent = Decimal(costs['spentUSD'])
        budget = Decimal(costs['budgetUSD'])
        delta = budget - spent
        def money(value):
            if 0 < abs(value) < Decimal('0.01'):
                return ('-' if value < 0 else '') + '<$0.01'
            return f'${value:.2f}'
        return dict(month=costs['month'], asOf=costs['asOf'], exact=costs['spentUSD'],
                    spent=money(spent), difference=money(abs(delta)), over=delta < 0,
                    percent=float(min(100, max(0, spent * 100 / budget))))


def snapshot(report):
    if report['schema_version'] not in (1, 2) or not isinstance(report['results'], dict):
        raise ValueError('需要 QuotaCheck v1 或 v2 快照')
    day = date.fromisoformat(report['date'])
    started = local_time(report['collected_at'])
    if day != started.date():
        raise ValueError('快照日期与北京时间不一致')
    cards = []
    weekly_resets = {}
    # v1 and earlier v2 files had no subscription descriptors.
    descriptors = [(key, sub) for key, item in report['results'].items()
                   for sub in item.get('subscriptions', [])]
    dynamic = report.get('subscriptions_version') == 1 or any('subscriptions' in item for item in report['results'].values())
    if not dynamic:
        descriptors = [(key, dict(id=ident, name=name, provider=provider,
                        group=name if key == 'antigravity' else ''))
                       for key, ident, name, provider in CARDS]
    for key, sub in sorted(descriptors, key=lambda pair: pair[1].get('order', 100)):
        ident, name = sub['id'], sub['name']
        if not re.fullmatch('[a-z][a-z0-9_-]{0,31}', ident) or not re.fullmatch(
                '#[A-Fa-f0-9]{6}', sub.get('color', '#4285ff')):
            raise ValueError('Invalid subscription metadata')
        provider = sub.get('provider', key)
        service = report['results'].get(key, {})
        if key == 'codex' and service.get('source') != 'codex_cli':
            provider = 'Codex 订阅'
        observed = service.get('collected_at')
        if not observed and report['schema_version'] == 1:
            observed = report['collected_at']
        stamp = local_time(observed) if observed else None
        stale = service.get('stale') or service.get('status') != 'ok' or not stamp or stamp.date() != day
        card = dict(id=ident, name=name, provider=provider, week=None, short=None,
                    time=stamp.strftime('%m/%d %H:%M:%S') if stamp else '')
        if dynamic:
            card['color'] = sub['color']
        for window in service.get('windows', []):
            group, _, period = window['label'].rpartition(' · ')
            if sub.get('group') and group != sub['group']:
                continue
            if key == 'grok' and group in ('Premium', 'Premium+', 'SuperGrok'):
                card['provider'] = group
            kind = window.get('kind')
            if kind == 'weekly' or period.lower() in ('每周', '每周限额', 'weekly limit', 'weekly'):
                slot = 'week'
            elif kind == '5h' or period.lower() in ('5 小时', '5小时', '5 hours', '5 hour'):
                slot = 'short'
            elif kind == 'current' or period.lower() in ('当前用量', 'current usage'):
                slot = 'short'
                card['current'] = True
            else:
                continue
            if card[slot] is not None:
                raise ValueError(f'{name} 的额度窗口重复')
            card[slot] = reading(window, service.get('percent_kind'))
            if slot == 'week' and not stale and window.get('reset_at'):
                reset = local_time(window['reset_at'])
                weekly_resets[ident] = reset.timestamp()
                card['countdown'] = countdown((reset - started).total_seconds())
        if stale:
            # Never show earlier values as current quota. Preserve provenance only.
            card['status'] = '历史' if stamp and (card['week'] or card['short']) else '不可用'
            card['week'] = card['short'] = None
        elif not card['week'] and not card['short']:
            card['status'] = '未提供'
        cards.append(card)
    cards.sort(key=lambda card: weekly_resets.get(card['id'], float('inf')))
    data = {'date': day.isoformat(), 'started': started.isoformat(), 'cards': cards}
    return data


def render(template, source, output=None, expected_date=None):
    report = json.loads(source.read_text(encoding='utf-8-sig'))
    match = re.fullmatch(r'quotacheck-(\d{4}-\d{2}-\d{2})\.json', source.name)
    if (match and match[1] != report['date']) or (expected_date and expected_date != report['date']):
        raise ValueError('JSON 日期与指定日期或文件名不符')
    target = output or Path.cwd() / f"quotacheck-{date.fromisoformat(report['date'])}.html"
    if target.resolve() == source.resolve():
        raise ValueError('请指定独立的 HTML 输出文件，不能覆盖输入')
    return render_report(template, report, target)


def render_report(template, report, target, *, private=False, private_costs=None, private_budget=None):
    """Render a supplied report without querying providers."""
    data = snapshot(report)
    if private:
        data['budgetUSD'] = private_costs['budgetUSD'] if private_costs else private_budget
        data['budget'] = budget_row(private_costs) if private_costs else None
    html = template.read_text(encoding='utf-8')
    if html.count(MARKER) != 1:
        raise ValueError(f'HTML 模板必须包含唯一的 {MARKER} 占位符')
    if target.suffix.lower() not in ('.html', '.htm') or target.resolve() == template.resolve():
        raise ValueError('请指定独立的 HTML 输出文件，不能覆盖输入')
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(html.replace(MARKER, payload))
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target


def main():
    parser = argparse.ArgumentParser(description='从 HTML 基础模板和当天的 QuotaCheck JSON 生成独立小组件。')
    parser.add_argument('--html', '--template', type=Path, required=True, help='基础模板路径')
    parser.add_argument('--json', type=Path, required=True, help='每日额度 JSON 路径')
    parser.add_argument('-o', '--output', type=Path, help='默认输出到当前目录的 quotacheck-YYYY-MM-DD.html')
    parser.add_argument('--date', help='可选，核对目标日期 YYYY-MM-DD，防止误用其他日期的快照')
    args = parser.parse_args()
    try:
        print(render(args.html, args.json, args.output, args.date))
    except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError) as error:
        parser.error(f'生成失败，检查模板和额度快照。{error}')


if __name__ == '__main__':
    main()
