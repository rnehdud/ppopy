"""Bounded numeric Server-Timing; no identity, payload, SQL, log or persistence."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter

_current = ContextVar('poppy_request_timing', default=None)
_NAMES = frozenset(('total', 'bootstrap', 'prepare', 'auth', 'read', 'work',
                    'release', 'assess', 'db', 'db_account', 'db_loop_read',
                    'db_loop_write', 'db_loop_reserve', 'db_begin_transaction',
                    'db_execute_statement', 'db_commit_transaction',
                    'db_rollback_transaction', 'db_origin_probe',
                    'db_fused_read', 'db_fused_write', 'kms'))


def record(name, seconds):
    values = _current.get()
    if values is not None and name in _NAMES:
        duration, count = values.get(name, (0., 0))
        values[name] = (duration + max(0., seconds), count + 1)


@contextmanager
def span(name):
    if _current.get() is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        record(name, perf_counter() - started)


def measured(name):
    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            with span(name):
                return fn(*args, **kwargs)
        return call
    return decorate


def timed_call(name, fn, *args, **kwargs):
    with span(name):
        return fn(*args, **kwargs)


def request_timing(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        values = {}
        token = _current.set(values)
        started = perf_counter()
        try:
            response = fn(*args, **kwargs)
            record('total', perf_counter() - started)
            if isinstance(response, dict) and isinstance(response.get('headers'), dict):
                # Each metric is bounded by a fixed name set; descriptions are counts only.
                response['headers']['Server-Timing'] = ', '.join(
                    f'{name};dur={duration*1000:.2f};desc="{count}"'
                    for name, (duration, count) in sorted(values.items()))
                if 'db' in values:
                    # Keep the existing client diagnostic name, now including
                    # the auth-transaction cleanup after a route returns.
                    response['headers']['Server-Timing'] += f', db_calls;desc="{values["db"][1]}"'
            return response
        finally:
            _current.reset(token)
    return call


def attach_kms_timing(client):
    """Observe SDK transport time without wrapping the client or retaining arguments."""
    events = getattr(client.meta, 'events', None)
    if events is None:
        return  # Non-SDK test doubles do not provide botocore events.
    key = 'poppy_numeric_timing_start'

    def before(context, **_):
        context[key] = perf_counter()

    def after(context, **_):
        started = context.pop(key, None)
        if started is not None:
            record('kms', perf_counter() - started)

    events.register('before-call.kms.*', before)
    events.register('after-call.kms.*', after)
    events.register('after-call-error.kms.*', after)
