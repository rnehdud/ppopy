"""Minimal saved-result projection for an already authorized mirror read.

Never invokes a model or returns questionnaire, account, record or product IDs.
Historical guidance is labelled with its original consultation timestamp.
"""
from datetime import datetime
import re

VERSION = 'poppy-mirror-display-v2'


def text(value, limit=16000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('Bounded saved display text required')
    return re.sub(r'\[(?:ID:\s*)?ref:[a-zA-Z0-9_.:-]+\]', '', value).strip()


def project(summary, agent=None):
    records = summary.get('records') if isinstance(summary, dict) else None
    if not isinstance(records, list) or len(records) > 1:
        raise ValueError('One saved consultation required')
    if not records:
        return {'version': VERSION, 'status': 'empty'}
    item = records[0]
    saved = item.get('summary')
    if saved is None:
        return {'version': VERSION, 'status': 'summary_unavailable'}
    stamp = item['collected_at']
    if not isinstance(stamp, str) or datetime.fromisoformat(stamp.replace('Z', '+00:00')).tzinfo is None:
        raise ValueError('Original saved timestamp required')
    value = dict(version=VERSION, status='saved', collected_at=stamp,
                 routine=text(saved['routine'], 400), result=text(saved['result'], 400),
                 solution=None, daily=None)
    if agent is None:
        return value
    response = agent['response']
    status = response['status']
    if status not in ('completed', 'held', 'awaiting_user'):
        raise ValueError('Known saved Solution state required')
    value['solution'] = dict(status=status, message=text(response['message']))
    if status != 'completed':
        value.update(status='held', routine='', result='')
        return value
    daily = agent.get('daily')
    if daily is not None:
        recommendation = daily['recommendation']
        state = recommendation['status']
        if state not in ('completed', 'held', 'awaiting_user'):
            raise ValueError('Known saved Daily state required')
        check = agent.get('daily_check')
        value['daily'] = dict(status=state, message=text(check['message'] if check else recommendation['message']), timeline=[])
        if state != 'completed' or agent.get('daily_check'):
            value.update(status='held', routine='', result='', solution=None)
            return value
        timeline = daily.get('timeline', [])
        if not isinstance(timeline, list) or len(timeline) > 12:
            raise ValueError('Bounded saved timeline required')
        for row in timeline:
            value['daily']['timeline'].append({key: text(row.get(key, ''), 2000)
                for key in ('slot', 'title', 'summary', 'time_label')})
    return value


def in_transaction(ctx, summary):
    from .app_quota_operation import _issue_server_quota_operation_context
    from .kb_preview import member_agent
    records = summary.get('records', [])
    agent = None
    from .app_owner_review_allowance import owner_review_access
    from .config_loader import load
    if records and load('member_agent').get('enabled') is True and owner_review_access(ctx.account,'routine_review',ctx.now):
        operation = _issue_server_quota_operation_context(records[0]['operation_ref'], 'routine_review')
        # This uses the existing owner window and encrypted source's original
        # consent/retention. The enclosing reader rechecks it before delivery.
        agent = member_agent.latest(ctx, operation)
        if agent is not None:
            agent = member_agent.view(agent)
    from .app_mirror_routine_projection import append_current_routine
    return append_current_routine(ctx, project(summary, agent))
