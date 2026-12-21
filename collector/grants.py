"""Read a single unambiguous, dated credit grant from the billing table."""
import re
from datetime import date
from html.parser import HTMLParser


class GrantTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        if tag in ('td', 'th') and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        if tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def billing_date(text):
    match = re.fullmatch(r'([A-Za-z]{3})\s+(\d{1,2}),\s*(\d{4})', text)
    if match:
        month, day, year = match.groups()
        months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
        return date(int(year), months.index(month.title()) + 1, int(day))
    match = re.fullmatch(r'(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?', text)
    if not match:
        raise ValueError('invalid date')
    return date(*map(int, match.groups()))


def cents(text):
    match = re.fullmatch(r'(?:US|USD)?\s*\$\s*(\d{1,9}|\d{1,3}(?:,\d{3}){1,2})(?:\.(\d{2}))?', text.strip())
    if not match:
        raise ValueError('invalid USD')
    return int(match[1].replace(',', '')) * 100 + int(match[2] or 0)


def parse_grant(html, today):
    # The page-wide counter is used/total. The Balance cell is remaining/total.
    table = GrantTable()
    table.feed(html)
    candidates = []
    for row in table.rows:
        if len(row) != 4 or row[1].lower() not in (
                'available', 'used', 'used up', 'depleted', 'exhausted', '可用', '已用完', '已耗尽'):
            continue
        received, expires = billing_date(row[0]), billing_date(row[3])
        if not received <= today <= expires:
            continue
        left, total = map(cents, row[2].split('/'))
        if not 0 <= left <= total or not total:
            raise ValueError('invalid balance')
        candidates.append(dict(remainingCents=left, totalCents=total,
                               received=received.isoformat(), expires=expires.isoformat()))
    if len(candidates) > 1:
        raise ValueError('ambiguous grant')
    return candidates[0] if candidates else None
