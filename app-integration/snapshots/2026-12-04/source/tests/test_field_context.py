"""Synthetic field preservation and old/new AFA parity, no inference downloads."""
from copy import deepcopy
import json

import pytest
from test_afa_v5_integration import bridge, doc, answer_until
from skin_engine.kb_preview import member_afa, field_context as context, recommendation_plan as plans
from skin_engine.kb_preview import context_explanations as wire, recommendation_slots as slots
from skin_engine.kb_preview.member_afa_public import response_view
from skin_engine.kb_preview.app_bridge import canonical


def enable(doc, frequency='7'):
    plans.enable_new_review(doc['afa_review'])
    envelope = {'revision': doc['portfolio_revision'], 'portfolio': {'products': [
        {'id': r['product_id'], 'frequency': frequency} for r in doc['rows']]}}
    context.enable(doc, envelope)


@pytest.fixture
def completed(bridge, doc):
    enable(doc)
    doc, display, _ = answer_until(bridge, doc, {'method.friction': 'strong', 'method.drying': 'rubbing_strongly'})
    return doc, display


@pytest.mark.parametrize('raw', ['0','1','6','7','unknown','user_does_not_remember','user_refused'])
def test_raw_frequency_and_nonresponse_preserved_without_changing_afa(bridge, doc, raw):
    for row in doc['rows']:
        row['frequency'] = 'regular' if raw == '7' else 'occasional' if raw in ('1','2','3','4','5','6') else 'unknown'
        row['confirmation']['frequency'] = {'value': row['frequency'], 'source': 'user_summary_confirmation'}
    old = deepcopy(doc)
    enable(doc, raw)
    bank = {'method.friction': 'strong', 'method.drying': 'rubbing_strongly'}
    _, before, old_questions = answer_until(bridge, old, bank)
    _, after, new_questions = answer_until(bridge, doc, bank)
    assert new_questions == old_questions
    assert after['behavior_guidance'] == before['behavior_guidance']
    assert after['afa_v5'] == before['afa_v5']
    rows = after['recommendation_plan']['context']['routine']
    assert all(r['frequency']['raw_value'] == raw for r in rows)
    assert all(r['frequency']['value_kind'] == 'routine_configuration' for r in rows)
    assert all(r['frequency']['observed_at'] is None for r in rows)
    assert rows[0]['frequency']['nonresponse_reason'] == (raw if not raw.isdigit() else None)


def test_context_wire_has_full_facts_status_burden_and_binding(completed):
    doc, display = completed
    plan = display['recommendation_plan']
    packets, rejected = wire.envelopes(plan)
    assert packets and not rejected
    packet = packets[0].packet
    assert packet['contract'] == 'poppy-explanation-context-v3'
    assert packet['context']['routine'] == plan['context']['routine']
    assert packet['context']['execution'] == plan['execution']
    assert packet['context']['judgment'] == plan['judgment']
    assert packet['context']['unresolved'] == plan['unresolved']
    assert len(packet['context']['facts']) > len(packet['items'][0]['facts'])
    for fact in packet['context']['facts'].values():
        assert {'observed_at','source','reference','validity','nonresponse_reason','reused'} <= fact.keys()
    assert 'execution_binding' in packet['items'][0]['core']
    assert packet['context']['execution_observation'] == 'NOT_COLLECTED'


def test_input_limit_skips_without_truncation_or_model_call(completed, monkeypatch):
    plan = completed[1]['recommendation_plan']
    cfg = deepcopy(wire.load('afa_context')); cfg['max_request_bytes'] = 20
    original = wire.load
    monkeypatch.setattr(wire, 'load', lambda name: cfg if name == 'afa_context' else original(name))
    packets, rejected = wire.envelopes(plan)
    assert not packets and set(rejected.values()) == {'CONTEXT_INPUT_LIMIT'}


def test_exact_receipt_stale_plan_and_extra_actions_rejected(completed):
    plan = completed[1]['recommendation_plan']
    packet = wire.envelopes(plan)[0][0]
    raw = canonical({'items': [{'slot': s, 'text': '확인된 설명'} for s in packet.slots]})
    good, _ = slots.validate_response(slots.receipt(packet, raw), packet, plan=plan, context_sha256=slots.digest(plan))
    assert good
    changed = deepcopy(plan); changed['plan_revision'] = 'changed'
    with pytest.raises(wire.ExplanationContractError):
        slots.validate_response(slots.receipt(packet, raw), packet, plan=changed, context_sha256=slots.digest(plan))
    bad = json.loads(raw); bad['items'][0]['update_user'] = True
    good, rejected = slots.validate_response(slots.receipt(packet, canonical(bad)), packet, plan=plan, context_sha256=slots.digest(plan))
    assert rejected


def test_public_view_excludes_private_context_and_preserves_legacy_reader(completed):
    _, display = completed
    public = response_view({'status': 'ready', 'display': display})['display']
    detail = public['recommendation']['context']
    assert detail['schema'] == 'poppy-context-display-v2'
    assert set(detail) == {'schema', 'groups', 'execution'}
    assert 'routine_source' not in canonical(public) and 'observed_at' not in canonical(public)
    old = deepcopy(display); old['recommendation_plan'].pop('context'); old['recommendation_plan'].pop('context_display')
    assert 'context' not in response_view({'status':'ready','display':old})['display']['recommendation']


def test_reopen_uses_frozen_display_not_current_config(completed,monkeypatch):
    display = completed[1]
    before = response_view({'status':'ready','display':display})
    monkeypatch.setitem(context.load('afa_context'),'display_version','future-incompatible-schema')
    assert response_view({'status':'ready','display':display}) == before


def test_unknown_old_frequency_not_reconstructed(bridge, doc):
    enable(doc); doc.pop('routine_source')
    _, display, _ = answer_until(bridge, doc, {})
    assert all(r['frequency']['raw_value'] is None for r in display['recommendation_plan']['context']['routine'])


def test_corrected_frequency_invalidates_original(bridge, doc):
    enable(doc)
    row = doc['rows'][0]
    updated = bridge.edit(doc, {'rows.' + row['id'] + '.frequency': 'occasional'})
    assert updated['routine_source']['rows'][row['id']]['invalidated']


def test_repeat_read_same_bytes_and_generated_proposal_never_mutates_user(completed, bridge):
    doc, display = completed
    original = deepcopy(doc)
    again = member_afa.assess(bridge, doc)
    assert json.loads(again['afa_display']) == display
    assert again['input'] == original
    class Provider:
        identity = {'contract': wire.load('afa_context')['explanation_contract']}
        def __call__(self, request):
            return slots.receipt(request, canonical({'items':[{'slot':s,'text':'확인된 범위의 설명'} for s in request.slots]}))
    view, stats, _ = wire.generate(display['recommendation_plan'], Provider(), development=True)
    assert stats['calls'] > 0 and stats['candidate_valid_units'] > 0
    assert view['core'] == display['recommendation_view']['core'] and doc == original
    assert stats['displayed_generated_units'] == 0  # semantic allowlist remains closed


def test_user_stop_is_not_sufficient(bridge, doc):
    enable(doc)
    first = member_afa.assess(bridge, doc)
    stopped = member_afa.edit(bridge, first['input'], 'afa.stop', 'stop')
    display = json.loads(member_afa.assess(bridge, stopped)['afa_display'])
    assert display['recommendation_plan']['context']['termination'] == 'USER_REQUEST'
    assert display['recommendation_plan']['context']['judgment']['status'] == 'PARTIAL'


def test_context_http_provider_sends_v3_once_and_preserves_receipt(completed):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    captured = []
    packet = wire.envelopes(completed[1]['recommendation_plan'])[0][0]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            captured.append(payload)
            body = canonical({'choices':[{'finish_reason':'stop','message':{'content':canonical({
                'items':[{'slot':s,'text':'합성 응답'} for s in packet.slots]})}}]}).encode()
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server = ThreadingHTTPServer(('127.0.0.1',0), Handler)
    thread = Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        provider = wire.ContextHTTPProvider('http://127.0.0.1:'+str(server.server_port), 'synthetic', revision='test')
        receipt = provider(packet)
        assert receipt.request_sha256 == packet.request_sha256 and len(captured) == 1
        sent = json.loads(captured[0]['messages'][1]['content'])
        assert sent == packet.packet and not captured[0]['stream']
    finally:
        server.shutdown();server.server_close();thread.join()


def test_context_pin_tampering_rejected(bridge,doc):
    enable(doc)
    doc['afa_review']['field_context_contract']['version']='unrecognized'
    with pytest.raises(context.UnavailablePinnedContract):member_afa.assess(bridge,doc)


def test_current_answer_is_not_labelled_reused(completed, monkeypatch):
    doc, display = completed
    key = 'use:test|method.friction'
    doc['afa_review'].setdefault('corrections', {})[key] = 'gentle'
    monkeypatch.setattr(plans, '_facts', lambda *args: {
        key: {'value': 'gentle', 'state': 'known', 'reference': 'sha256:prior'},
        'another': {'value': 'strong', 'state': 'known', 'reference': 'sha256:prior'}})
    plan = deepcopy(display['recommendation_plan'])
    context.attach(plan, doc, None, [], display)
    assert not plan['context']['facts'][key]['reused']
    assert plan['context']['facts']['another']['reused']


def test_odd_unit_limit_never_overflows_last_batch(completed, monkeypatch):
    plan = deepcopy(completed[1]['recommendation_plan'])
    unit = plan['units'][0]
    plan['units'] = [{**deepcopy(unit), 'unit_id': 'unit-' + str(i)} for i in range(4)]
    policy = {**slots.policy(), 'max_units': 3}
    monkeypatch.setattr(slots, 'policy', lambda: policy)
    packets, rejected = wire.envelopes(plan)
    sent = [b['unit_id'] for p in packets for b in p.slots.values()]
    assert sent == ['unit-0', 'unit-1', 'unit-2']
    assert rejected == {'unit-3': 'UNIT_LIMIT'}
