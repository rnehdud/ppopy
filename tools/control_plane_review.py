"""Local preview adaptation, without Recommendation Plan or KB-to-SLM injection.

Pin the acquisition policy per new session. Display already-supported AFA decisions
outside the SLM boundary, including partial results and their unresolved scopes.
"""
from copy import deepcopy
import re

from skin_engine.dev_afa.v5_policy import policy_config, fingerprint
from skin_engine.kb_preview.member_afa import _environment
from skin_engine.kb_preview.member_afa_clarity_v5 import walk, edit
from tools.control_plane_acquisition import PROFILE, DISCOMFORT, PurposeAdapter

if PROFILE['production_enabled'] is not False:
    raise ValueError('Preview policy only')

NONANSWERS = {'unknown', 'skip', 'skipped', 'declined', 'not_applicable', 'conflicting'}
BLOCKING_JUDGMENTS = {'HOLD', 'SAFETY_HOLD', 'STOP_HOLD'}


def pin_policy(bridge, doc):
    policy = policy_config()
    policy['version'] = PROFILE['version']
    policy['preview_profile'] = deepcopy(PROFILE)
    policy['coverage'] = {**policy['coverage'], 'requested_goal':doc['context']['goal'],
                          'purpose_scope':deepcopy(PROFILE['purposes'][doc['context']['goal']])}
    for field in PROFILE['excluded_question_templates']:
        policy['question_costs'].pop(field, None)
    policy['question_costs'][DISCOMFORT] = {'cost':1, 'reason':'Current product discomfort; no inference about individual instructions'}
    review = doc['afa_review']
    review['policy_snapshot'] = policy
    review['policy_hash'] = fingerprint(policy)
    adapter = PurposeAdapter(bridge)
    review['contract'] = adapter.contract(adapter.prepare(_environment(bridge, doc), doc), policy)
    # No inserted answer, no invented ordinary/label-matched fact.
    return bridge, doc


def scoped_name(doc, catalog, target):
    if target is None:
        return '현재 루틴'
    if not isinstance(target, str):
        return None
    if ',' in target:
        names = [scoped_name(doc, catalog, scope) for scope in target.split(',')]
        return ' / '.join(dict.fromkeys(names)) if all(names) else None
    row_id, _, period = target.partition('~')
    row = next((r for r in doc['rows'] if r['id'] == row_id), None)
    if row is None:
        return None
    name = catalog.get(row['product_id'], {}).get('name')
    if not name:
        return None
    return name + {'morning':' · 아침', 'evening':' · 저녁'}.get(period, '')


def review_message(session, response):
    result = session.last_afa_result or {}
    decisions = result.get('decisions') or []
    safety_stop = (result.get('stop_trigger') == 'GLOBAL_SAFETY_STOP'
                   or result.get('judgment', {}).get('status') in {'SAFETY_HOLD', 'STOP_HOLD'})
    blocked = (response.status == 'held' or safety_stop
               or result.get('judgment', {}).get('status') in BLOCKING_JUDGMENTS)
    catalog = session.bridge.engine.catalog
    sections, changes, maintained = [], [], []
    for decision in ([] if blocked else decisions):
        name = scoped_name(session.doc, catalog, decision.get('target', ''))
        text = decision.get('text')
        if not name or not isinstance(text, str) or not text.strip():
            continue
        if decision['id'] == 'simplify_confirmed_layers':
            period = str(decision.get('target', '')).split(',')[0].partition('~')[2]
            name = {'morning':'아침 보습 단계', 'evening':'저녁 보습 단계'}.get(period, name)
        line = f'{name}: {text}'
        bucket = maintained if decision['id'].startswith('keep') else changes
        if line not in bucket:
            bucket.append(line)

    if changes:
        sections.append('### 바꿔볼 점\n' + '\n'.join(changes))
    if maintained:
        sections.append('### 유지할 점\n' + '\n'.join(maintained))
    if not changes and not maintained:
        sections.append('### 이번 점검 결과\n' + (
            '확인한 답변만으로는 사용 방법을 바꿀 근거가 충분하지 않아요.' if blocked else
            '답변한 항목에서 추가로 바꿀 행동은 확인되지 않았어요. 전체 루틴이 적절하다는 판정은 아니에요.'))

    care_sources = sorted({ref for decision in ([] if blocked else decisions)
                           for ref in decision.get('evidence', []) if isinstance(ref, str) and ref.startswith(('https://www.aad.org/','https://www.fda.gov/'))})
    if care_sources:
        sections.append('### 안내 근거\n' + '\n'.join(care_sources))

    # Controls carry the exact question and label from this evaluated session.
    # Use scoped keys, not the SLM's field-only observations (which merge AM/PM).
    controls = {c['path']:c for c in session.last_controls}
    facts, unanswered = [], []
    for key, value in session.doc['afa_review']['history']:
        control = controls.get(key)
        if not control or key.startswith(('afa.', 'plan.')):
            continue
        label = control.get('labels', {}).get(value)
        if label is None:
            continue
        if key.endswith('|context.product_discomfort'):
            label = {'ordinary': '아니오', 'exception': '예'}.get(value, label)
        line = f"{control['text']} → {label}"
        (unanswered if value in NONANSWERS else facts).append(line)
    holds = list(dict.fromkeys(result.get('withheld') or []))
    if holds:
        # Keep the exact scope/topic; remove the generic repeated suffix and
        # its fixed particle (e.g. "덧바르기은"). Preserve specific safety copy.
        holds = [re.sub(r'^(.*)은 확인되지 않은 조건이 있어 일부 안내를 보류해요\.$',
                        r'\1: 확인되지 않은 조건이 있어 안내를 보류해요.', line) for line in holds]
        sections.append('### 아직 판단하지 못한 부분\n' + '\n'.join(holds))
    goal = session.doc.get('context', {}).get('goal', 'review')
    sections.append('### 이번 점검의 범위\n' + PROFILE['purposes'][goal]['scope'] + '\n' + PROFILE['unassessed_notice'])
    # Keep the safety guardrail/fallback message on global holds; never use a
    # supported local action to overrule global safety or individual direction.
    if safety_stop:
        sections.append(response.message)
    elif not response.trace or not response.trace.slm_fallback_used:
        sections.append('### 추가 설명\n' + response.message)
    # The model citation contract remains unchanged; KB actions are a separate
    # deterministic presentation, never disguised as model citations.
    for title, lines in [('확인한 답변', facts), ('답변이 남은 항목', unanswered)]:
        if lines:
            sections.append('### ' + title + '\n' + '\n'.join(lines))
    message = '\n\n'.join(sections)
    if len(message) > 16000:
        # Preserve the guarded output instead of truncating a safety condition.
        return response.message, response.evidence_refs
    return message, response.evidence_refs


class ReviewHub:
    """Compose with the pinned team Hub; existing v3 wire models stay unchanged."""
    def __init__(self, hub):
        self.hub = hub
        def assess(bridge, doc):
            if 'policy_snapshot' not in doc['afa_review']:
                pin_policy(bridge, doc)
            adapter = PurposeAdapter(bridge)
            env = _environment(bridge, doc)
            result, controls, _ = walk(env, doc['afa_review'], doc=doc, adapter=adapter)
            if result['question']:
                names = adapter.prepare(env, doc)['names']
                result['question']['scope_label'] = names.get(result['question']['scope'])
            return result, controls
        hub._afa_assess = assess
        hub._afa_edit = lambda bridge, doc, key, value: edit(bridge, doc, key, value, adapter=PurposeAdapter(bridge))

    def __getattr__(self, name):
        return getattr(self.hub, name)

    async def handle_turn(self, request):
        response = await self.hub.handle_turn(request)
        return self._format_response(request.request_id, response)

    async def handle_ios_bridge_turn(self, request_id, payload, *, catalog=None):
        response = await self.hub.handle_ios_bridge_turn(request_id, payload, catalog=catalog)
        return self._format_response(request_id, response)

    def _format_response(self, request_id, response):
        if response.status == 'awaiting_user':
            return response
        session = self.hub._sessions[request_id]
        message, refs = review_message(session, response)
        return type(response).model_validate({**response.model_dump(), 'message':message, 'evidence_refs':refs})
