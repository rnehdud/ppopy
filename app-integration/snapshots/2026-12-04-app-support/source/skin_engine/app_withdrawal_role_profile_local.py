"""Fixed offline role profiles; no credential or membership provisioning."""
from .config_loader import load
from .app_withdrawal_request_db_origin_local import _ROLES


def physical_role(role, profile):
    p = load('app_withdrawal_role_profile_local')
    expected = dict(version='1.0.0', runtime_registered=False,
        scope='isolated_explicit_withdrawal_role_profile',
        profiles={'legacy_isolated': {}, 'separated_account': {
            'miray_app_account_service': 'miray_app_withdrawal_account_capability'}})
    if p != expected or p['runtime_registered'] is not False:
        raise RuntimeError('fixed isolated withdrawal role profiles required')
    if role not in _ROLES or type(profile) is not str or profile not in p['profiles']:
        raise ValueError('explicit fixed logical role and profile required')
    return p['profiles'][profile].get(role, role)
