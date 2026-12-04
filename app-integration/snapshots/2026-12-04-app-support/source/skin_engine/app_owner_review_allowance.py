"""Finite, server-only owner QA window. Never grants membership, consent or paid search.
The checked-in policy is OFF. Deployment may bind one approved account digest and
one non-renewing window; normal allocations and their completed records stay intact.
"""
from datetime import datetime,timedelta,timezone
import hashlib,hmac,re
from .config_loader import load

VERSION='poppy-owner-routine-review-v1'

def owner_review_access(account_ref,feature,now):
    if feature!='routine_review':return None
    p=load('app_owner_review_allowance')
    keys={'version','enabled','grant_id','account_sha256','starts_at','expires_at','max_units'}
    if set(p)!=keys or p['version']!=VERSION or type(p['enabled']) is not bool:
        raise ValueError('Exact owner review policy required')
    if not p['enabled']:return None
    if (not isinstance(account_ref,str) or not re.fullmatch(r'sha256:[0-9a-f]{64}',account_ref)
        or not isinstance(p['account_sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',p['account_sha256'])
        or not isinstance(p['grant_id'],str) or not re.fullmatch(r'owner-ui-review-[0-9]{8}-v[1-9][0-9]*',p['grant_id'])
        or type(p['max_units']) is not int or not 1<=p['max_units']<=30):
        raise ValueError('Bounded owner review policy required')
    def date(v):
        if not isinstance(v,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z',v):raise ValueError('UTC review window required')
        return datetime.fromisoformat(v.replace('Z','+00:00'))
    start,end=date(p['starts_at']),date(p['expires_at'])
    if not start<end<=start+timedelta(days=7):raise ValueError('Nonrenewing review window required')
    if now.tzinfo is None:raise ValueError('Server UTC clock required')
    if not hmac.compare_digest(hashlib.sha256(account_ref.encode()).hexdigest(),p['account_sha256']):return None
    if not start<=now.astimezone(timezone.utc)<end:return None
    return {k:p[k] for k in ('version','grant_id','starts_at','expires_at','max_units')}
