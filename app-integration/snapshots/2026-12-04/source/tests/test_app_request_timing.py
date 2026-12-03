from types import SimpleNamespace
import pytest
from skin_engine import app_request_timing as timing


def test_request_metrics_are_numeric_bounded_and_reset():
    @timing.request_timing
    def run():
        timing.record('db',.1);timing.record('db',.2)
        timing.record('member-id-secret',5)
        return {'headers':{},'body':'unchanged'}
    first=run()
    assert 'db;dur=300.00;desc="2"' in first['headers']['Server-Timing']
    assert 'secret' not in first['headers']['Server-Timing']
    assert first['body']=='unchanged' and timing._current.get() is None
    assert 'db;dur=300.00;desc="2"' in run()['headers']['Server-Timing']


def test_exception_and_nested_request_do_not_leak_measurements():
    @timing.request_timing
    def broken():
        timing.record('db',1)
        raise ValueError('test')
    with pytest.raises(ValueError):broken()
    assert timing._current.get() is None
    @timing.request_timing
    def outer():
        with pytest.raises(ValueError):broken()
        with timing.span('assess'):pass
        return {'headers':{}}
    header=outer()['headers']['Server-Timing']
    assert 'assess;' in header and 'db;' not in header


def test_kms_events_record_time_without_replacing_client_or_retaining_arguments():
    handlers={}
    events=SimpleNamespace(register=lambda name,callback:handlers.__setitem__(name,callback))
    client=SimpleNamespace(meta=SimpleNamespace(events=events))
    timing.attach_kms_timing(client)
    context={}
    @timing.request_timing
    def run():
        handlers['before-call.kms.*'](context=context,params={'secret':'never copied'})
        handlers['after-call.kms.*'](context=context,parsed={'secret':'never copied'})
        handlers['after-call-error.kms.*'](context=context,exception=ValueError('private'))
        return {'headers':{}}
    h=run()['headers']['Server-Timing']
    assert 'kms;dur=' in h and 'desc="1"' in h and context=={}
    assert 'secret' not in h and 'private' not in h
