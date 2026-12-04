"""Owner-only activation must not widen QA access or reinterpret stored turns."""
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace

import pytest

from skin_engine import app_owner_review_allowance as allowance
from skin_engine.kb_preview import member_rounds


@pytest.fixture
def rollout(monkeypatch):
    account='sha256:'+'1'*64
    policy=dict(version='afa-v5-owner-validation-v1',owner_review_grant_id='owner-ui-review-20261127-v1',
                member_version='member-whole-afa-v10')
    grant=dict(version=allowance.VERSION,enabled=True,grant_id=policy['owner_review_grant_id'],
               account_sha256=sha256(account.encode()).hexdigest(),starts_at='2026-11-27T06:44:00Z',
               expires_at='2026-12-04T06:44:00Z',max_units=30)
    monkeypatch.setattr(member_rounds,'load',lambda _:policy)
    monkeypatch.setattr(allowance,'load',lambda _:grant)
    return policy,grant,SimpleNamespace(account=account,now=datetime(2026,11,29,tzinfo=timezone.utc))


def test_only_existing_owner_inside_original_window(rollout):
    policy,grant,ctx=rollout
    assert member_rounds._new_afa_version(ctx)=='member-whole-afa-v12'
    ctx.account='sha256:'+'2'*64
    assert member_rounds._new_afa_version(ctx) is None
    ctx.account='sha256:'+'1'*64
    for now in (datetime(2026,11,26,tzinfo=timezone.utc),datetime(2026,12,4,6,44,tzinfo=timezone.utc)):
        ctx.now=now
        assert member_rounds._new_afa_version(ctx) is None


def test_off_or_different_grant_never_activates(rollout):
    policy,grant,ctx=rollout
    grant['enabled']=False
    assert member_rounds._new_afa_version(ctx) is None
    grant['enabled']=True
    policy['owner_review_grant_id']='owner-ui-review-20261128-v1'
    assert member_rounds._new_afa_version(ctx) is None
    policy['owner_review_grant_id']=None
    assert member_rounds._new_afa_version(ctx) is None


def test_malformed_policy_fails_closed(rollout):
    policy,_,ctx=rollout
    policy['owner_review_grant_id']='all'
    with pytest.raises(ValueError):
        member_rounds._new_afa_version(ctx)
