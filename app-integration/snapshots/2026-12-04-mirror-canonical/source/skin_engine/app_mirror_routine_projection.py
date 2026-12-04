"""Project the owner's current declared routine into bounded display-only rows.

Order comes from the validated portfolio. Catalog products use the same pinned
single-product names as the app. No questionnaire or identifiers are emitted.
"""
from datetime import date
import re
from .app_routine_portfolio import validate_portfolio
from .canonical_catalog import load as load_catalog


def _product_name(item, records):
    if item['match_source'] != 'catalog':
        return item['name']
    row = records.get(item['id'])
    if row is not None:
        if (item['brand'] != row['brand']
                or item['name'] not in [row['name'], row['unresolved_label'], *row['original_names']]
                or item['option'] not in row['original_options']):
            return item['brand'] + ' 제품 · 제품 정보 확인 필요'
        if row['name']:
            return row['name']
        # Preserve the catalog's unresolved identity and full sales history.
        # Only the visible title omits a trailing promotional bundle suffix.
        return re.split(r'\s+기획(?=\s|\(|$)', row['original_names'][0], maxsplit=1)[0].strip()
    return item['brand'] + ' 제품 · 제품 정보 확인 필요'


def routine_rows(envelope, date_key):
    portfolio = validate_portfolio(envelope['portfolio'])
    weekday = date.fromisoformat(date_key).isoweekday()
    products = {item['id']: item for item in portfolio['products']}
    records = load_catalog()['records'] if any(
        item['match_source'] == 'catalog' for item in products.values()) else {}
    plans = portfolio.get('weekly_plans', {})
    rows = []
    for period, slot, label in [('am', 'morning', '아침'), ('pm', 'evening', '저녁')]:
        names = []
        unset = 0
        water = period == 'am' and portfolio.get('morning_water_only', False)
        unknown_category = False
        for key in portfolio['periods'][period]:
            item = products[key]
            if water and item.get('category') == 'cleanser':
                continue
            plan = plans.get(key)
            # Same rule as the app's home routine: only declared weekdays count.
            if not plan or plan['mode'] == 'unset':
                unset += 1
                continue
            if weekday not in plan[period]:
                continue
            if water and item.get('category') is None:
                unknown_category = True
            name = re.sub(r'\s+', ' ', _product_name(item, records)).strip()
            brand = re.sub(r'\s+', ' ', item['brand']).strip()
            if not name:
                raise ValueError('A saved product name is required')
            names.append(name if not brand or name.startswith(brand) else brand + ' ' + name)
        steps = (['물 세안'] if water else []) + names
        lines = [f'{i}. {name}' for i, name in enumerate(steps, 1)]
        if not lines:
            lines = ['오늘 이 시간대에 사용하도록 저장한 제품이 없어요.']
        if unset:
            lines.append(f'사용 요일 미설정 {unset}개 · 앱에서 확인해 주세요.')
        summary = '\n'.join(lines)
        if unknown_category:
            summary = '물 세안과 제품 구분을 앱에서 확인해 주세요.'
        if len(summary) > 2000:
            summary = '저장한 루틴이 길어 전체 목록은 앱에서 확인해 주세요.'
        rows.append(dict(slot='routine_' + slot, title=label + ' 루틴',
                         time_label=date_key, summary=summary))
    return rows


def append_current_routine(ctx, display):
    if display.get('status') != 'saved':
        return display
    from zoneinfo import ZoneInfo
    from .kb_preview.member_completion import _portfolio_snapshot
    # Existing account/consent transaction and original portfolio advisory lock.
    # The caller still verifies source lifetimes and member binding before return.
    envelope, _ = _portfolio_snapshot(ctx)
    rows = routine_rows(envelope, ctx.now.astimezone(ZoneInfo('Asia/Seoul')).date().isoformat())
    daily = display.get('daily')
    if daily is None:
        daily = dict(status='completed', message='', timeline=[])
        display['daily'] = daily
    if len(daily['timeline']) + len(rows) > 12:
        # Keep all existing guidance; the client shows an explicit missing view.
        return display
    daily['timeline'].extend(rows)
    return display
