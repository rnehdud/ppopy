"""Declared weekly intentions, kept separate from observed historic frequency."""
from datetime import date
from .config_loader import load


def validate_weekly_plan(value):
    policy = load('routine_weekly_schedule')
    if not isinstance(value,dict) or set(value)!={'mode','am','pm'} or value['mode'] not in policy['modes']:
        raise ValueError('invalid weekly plan')
    for period in ('am','pm'):
        values=value[period]
        if not isinstance(values,list) or any(type(v) is not int or v not in policy['iso_weekdays'] for v in values) or len(set(values))!=len(values):
            raise ValueError('invalid weekly weekdays')
    count=len(value['am'])+len(value['pm'])
    if value['mode'] in ('as_needed','unset') and count or value['mode']=='weekdays' and not count:
        raise ValueError('invalid weekly plan count')
    if value['mode']=='daily' and (not count or any(len(value[p]) not in (0,7) for p in ('am','pm'))):
        raise ValueError('invalid daily plan')
    return dict(mode=value['mode'],am=sorted(value['am']),pm=sorted(value['pm']))


def planned_product_ids(portfolio,date_key,period):
    if period not in ('am','pm'):raise ValueError('invalid plan period')
    weekday=date.fromisoformat(date_key).isoweekday()
    plans=portfolio.get('weekly_plans',{})
    return [key for key in portfolio['periods'][period] if weekday in plans.get(key,{}).get(period,[])]
