"""Offline disabled budget-row proposal. No approval, SDK or SQL execution."""
from datetime import datetime, timezone
from decimal import Decimal
import re

from skin_engine.app_public_product_budget import protocol_sha256
from skin_engine.app_public_product_protocol import reservation_micro_usd, _rules


def prepare(*, budget_ref, budget_micro_usd, maximum_attempts, minimum_interval_seconds, expires_at, now):
    p=_rules(now);amount=reservation_micro_usd(now=now)
    if (type(budget_ref) is not str or re.fullmatch(r'public-[a-z0-9-]{1,90}',budget_ref) is None
            or type(budget_micro_usd) is not int or not amount<=budget_micro_usd<2**53
            or type(maximum_attempts) is not int or not 1<=maximum_attempts<2**31
            or type(minimum_interval_seconds) is not int or not 1<=minimum_interval_seconds<=86400
            or type(expires_at) is not datetime or expires_at.tzinfo is None):
        raise ValueError('explicit bounded public budget proposal required')
    expiry=expires_at.astimezone(timezone.utc)
    if not now<expiry<=min(datetime.fromisoformat(p['pricing_expires_at']),datetime.fromisoformat(p['model_not_after'])):
        raise ValueError('original reviewed price/model expiry bounds required')
    limits=p['limits'];price=p['pricing']
    values=dict(budget_ref=budget_ref,expires_at=expiry.isoformat(),protocol_sha256=protocol_sha256(now=now),
        budget_micro_usd=budget_micro_usd,maximum_attempts=maximum_attempts,minimum_interval_seconds=minimum_interval_seconds,
        maximum_input_tokens=limits['maximum_input_tokens'],maximum_output_tokens=limits['maximum_output_tokens'],
        extra_search_input_tokens=limits['extra_search_input_tokens'],reservation_micro_usd=amount)
    for name,key,scale in [('input_micro_usd_per_million','input_usd_per_million',1000000),
                           ('output_micro_usd_per_million','output_usd_per_million',1000000),
                           ('web_call_micro_usd','web_search_usd_per_thousand',1000)]:
        number=Decimal(price[key])*scale
        if number!=int(number):raise ValueError('exact integer micro-dollar price required')
        values[name]=int(number)
    columns=list(values)
    sql='INSERT INTO app_public_product_control.budget ('+','.join(columns)+') VALUES ('+','.join(
        'CAST(:'+key+' AS timestamptz)' if key=='expires_at' else ':'+key for key in columns)+')'
    return dict(kind='OFFLINE_DISABLED_PUBLIC_PRODUCT_BUDGET_NOT_APPROVAL',AWS_calls=0,SQL_executed=0,
        owner_approval_required_before_enablement=True,disabled=True,automatic_renewal=False,
        migration='db/app/0098_app_public_product_budget_review.sql',seed_sql=sql,seed_parameters=values,
        new_NOLOGIN_roles=1,new_LOGIN_roles=0,new_functions=3,new_tables=1,
        reservation_is_invoice=False)
