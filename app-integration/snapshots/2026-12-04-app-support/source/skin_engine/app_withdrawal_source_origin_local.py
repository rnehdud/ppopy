"""OFF paired source/restore origin guard, not operating source trust proof.

DB-issued cluster+database identities bind the local adapters. Each authority
read rechecks both primary origins before and after the payload-free query.
Provisioning/trusted source choice, backups and replica freshness remain gated.
"""
from tools.p3_a05_retention import _guard_app_history_worker, _returned_rows
from .app_withdrawal_restore import read_authoritative_withdrawal_evidence
from .config_loader import load

_ISSUER = object()
_ROLES = {'authority': 'miray_app_withdrawal_source_origin_reader',
          'restore': 'miray_app_withdrawal_target_origin_reader'}
_QUERY = '''SELECT cluster_identifier,database_oid,in_recovery,current_user AS reader_role
    FROM service.app_withdrawal_database_origin()'''


def _policy():
    _guard_app_history_worker(restore_rehearsal=True)
    p = load('app_withdrawal_source_origin_local')
    if (p.get('scope') != 'isolated_local_review'
            or any(p.get(k) is not False for k in ('enabled', 'runtime_registered', 'public_enabled', 'whole_erasure_receipt'))
            or p.get('payload_fields_read') != [] or p.get('require_distinct_databases') is not True
            or p.get('require_primary') is not True
            or any(type(p.get(k)) is not int for k in ('default_account_limit', 'maximum_account_limit'))
            or not 1 <= p['default_account_limit'] <= p['maximum_account_limit'] <= 500):
        raise RuntimeError('withdrawal source origin local policy unavailable')
    return p


class ServerIsolatedWithdrawalOrigin:
    __slots__ = ('_identity', '_purpose')
    def __init__(self, identity, purpose, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError('DB-issued isolated withdrawal origin required')
        object.__setattr__(self, '_identity', identity)
        object.__setattr__(self, '_purpose', purpose)

    def __setattr__(self, name, value):
        raise AttributeError('isolated withdrawal origin is immutable')


def read_isolated_withdrawal_origin(execute, *, purpose):
    _policy()
    if purpose not in _ROLES or not callable(execute):
        raise ValueError('fixed isolated origin purpose and trusted adapter required')
    rows = _returned_rows(execute(_QUERY, formatted=True))
    fields = {'cluster_identifier', 'database_oid', 'in_recovery', 'reader_role'}
    if (len(rows) != 1 or set(rows[0]) != fields
            or rows[0]['reader_role'] != _ROLES[purpose]
            or type(rows[0]['cluster_identifier']) is not str
            or not rows[0]['cluster_identifier'].isascii() or not rows[0]['cluster_identifier'].isdigit()
            or not 1 <= int(rows[0]['cluster_identifier']) < 2**64
            or rows[0]['cluster_identifier'] != str(int(rows[0]['cluster_identifier']))
            or type(rows[0]['database_oid']) is not int or not 1 <= rows[0]['database_oid'] < 2**32
            or rows[0]['in_recovery'] is not False):
        raise RuntimeError('primary withdrawal database origin unconfirmed')
    return ServerIsolatedWithdrawalOrigin((rows[0]['cluster_identifier'], rows[0]['database_oid']), purpose, _issuer=_ISSUER)


class PostgresIsolatedWithdrawalAuthority:
    def __init__(self, *, source_execute, target_origin_execute, source_origin, target_origin):
        _policy()
        if (not callable(source_execute) or not callable(target_origin_execute)
                or type(source_origin) is not ServerIsolatedWithdrawalOrigin
                or type(target_origin) is not ServerIsolatedWithdrawalOrigin
                or source_origin._purpose != 'authority' or target_origin._purpose != 'restore'
                or source_origin._identity == target_origin._identity):
            raise ValueError('distinct DB-issued authority and restore origins required')
        self.source_execute, self.target_origin_execute = source_execute, target_origin_execute
        self.source_origin, self.target_origin = source_origin, target_origin

    def _check_origins(self):
        source = read_isolated_withdrawal_origin(self.source_execute, purpose='authority')
        target = read_isolated_withdrawal_origin(self.target_origin_execute, purpose='restore')
        if (source._identity != self.source_origin._identity or target._identity != self.target_origin._identity
                or source._identity == target._identity):
            raise RuntimeError('withdrawal adapter database origin changed; fresh review required')

    def read(self, *, limit=None):
        p = _policy()
        bound = p['default_account_limit'] if limit is None else limit
        if type(bound) is not int or not 1 <= bound <= p['maximum_account_limit']:
            raise ValueError('complete bounded authority snapshot required')
        self._check_origins()
        evidence = read_authoritative_withdrawal_evidence(self.source_execute, limit=bound)
        self._check_origins()
        return evidence
