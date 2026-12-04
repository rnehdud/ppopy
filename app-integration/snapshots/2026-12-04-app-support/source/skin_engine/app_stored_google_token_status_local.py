"""Opt-in same-event Google grant status; metadata only, no provider request."""
import re
from .config_loader import load
from .app_stored_apple_token_status_local import _read_original_status


def policy():
    p=load('app_stored_google_token_status_local')
    expected=dict(version='1.0.0-local-20261018',scope='explicit_TEST_stored_google_token_status_candidate',
        selected=p.get('selected'),runtime_registered=False,public_enabled=False,provider_calls=0,
        credential_fields_read=[],original_lookup_seconds=300,whole_erasure_receipt=False,
        helper_body_sha256=p.get('helper_body_sha256'))
    if (p!=expected or any(type(p[k]) is not type(v) for k,v in expected.items())
            or type(p['selected']) is not bool or type(p['helper_body_sha256']) is not str
            or re.fullmatch(r'[0-9a-f]{64}',p['helper_body_sha256']) is None):
        raise RuntimeError('stored Google status policy unconfirmed')
    return p


def read_original_status(execute,tx,*,lookup_args):
    return _read_original_status(execute,tx,lookup_args=lookup_args,p=policy(),provider='google')
