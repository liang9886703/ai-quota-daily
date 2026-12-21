#!/usr/bin/env python3
"""Render one local QuotaCheck JSON snapshot with the supplied HTML widget template."""
import argparse
import json
import os
import re
import tempfile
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


def credit_grant(service, day):
    if (not isinstance(service, dict) or service.get('status') != 'ok' or service.get('stale')
            or not isinstance(service.get('windows'), list) or len(service['windows']) != 1):
        return None
    try:
        if local_time(service['collected_at']).date() != day:
            return None
        grant = service['windows'][0]['grant']
        left, total = grant['remainingCents'], grant['totalCents']
        start, end = (date.fromisoformat(grant[k]) for k in ('received', 'expires'))
        if (type(left) is int and type(total) is int and 0 <= left <= total <= 99999999999
                and total and start <= day <= end):
            return dict(remainingCents=left, totalCents=total, received=start.isoformat(), expires=end.isoformat())
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


def snapshot(report):
    if report['schema_version'] not in (1, 2) or not isinstance(report['results'], dict):
        raise ValueError('需要 QuotaCheck v1 或 v2 快照')
    day = date.fromisoformat(report['date'])
    started = local_time(report['collected_at'])
    if day != started.date():
        raise ValueError('快照日期与北京时间不一致')
    cards = []
    weekly_resets = {}
    for key, ident, name, provider in CARDS:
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
        for window in service.get('windows', []):
            group, _, period = window['label'].rpartition(' · ')
            if key == 'antigravity' and group != name:
                continue
            if key == 'grok' and group in ('Premium', 'Premium+', 'SuperGrok'):
                card['provider'] = group
            if period.lower() in ('每周', '每周限额', 'weekly limit', 'weekly'):
                slot = 'week'
            elif period.lower() in ('5 小时', '5小时', '5 hours', '5 hour'):
                slot = 'short'
            elif key == 'gemini_web' and period.lower() in ('当前用量', 'current usage'):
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
    api = report['results'].get('openai_api', {})
    grant = credit_grant(api, day)
    if grant:
        data['grant'] = grant
    elif isinstance(api, dict) and api:
        data['grantStatus'] = '历史' if api.get('stale') else '未读取'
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


def render_report(template, report, target):
    """Render directly from memory so Live never needs to archive raw JSON."""
    data = snapshot(report)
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
