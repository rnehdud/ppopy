"""Audit actual DB receipts and pinned TEST key proofs without runtime activation."""
import hashlib
import io
import json
import zipfile
from .app_withdrawal_reader_context_capture import FN_SHA, ROLES
from .verify_app_withdrawal_test_key_possession import verify as verify_keys


def require(value):
    if not value: raise ValueError('withdrawal actual evidence chain unconfirmed')


def object_bytes(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 65536)
    def pairs(items):
        value = {}
        for k, v in items:
            require(k not in value)
            value[k] = v
        return value
    value = json.loads(raw, object_pairs_hook=pairs)
    require(type(value) is dict)
    return value


def audit(*, origin_ledger, receipt_zip, source_identity_sha256,
          key_plan=None, key_receipt=None, key_receipt_sha256=None):
    try:
        ledger = object_bytes(origin_ledger)
        require(ledger['kind'] == 'ACTUAL_SOURCE_RESTORE_ORIGIN_READER_CONTEXT_VERIFIED' and
                ledger['actor'] == 'automation' and ledger['SDK_calls'] == 24 and
                ledger['rollback_ACK_count'] == 2 and ledger['COMMIT_calls'] == 0)
        require(all(ledger[k] is True for k in ('source_reader_verified','restore_reader_verified',
            'function_body_owner_security_profile_verified','distinct_primary_database_tuple_verified',
            'temporary_membership_baseline_restored')))
        require(all(ledger[k] is False for k in ('persistent_privileges_changed',
            'raw_member_or_secret_values_read','runtime_registered','whole_erasure_verified')))
        require(type(receipt_zip) is bytes and len(receipt_zip) <= 32768 and
                hashlib.sha256(receipt_zip).hexdigest() == ledger['artifacts']['cloud-receipt.zip']['sha256'])
        expected = {f'{p}/{n}.json' for p in ('source','restore') for n in ('attempt','baseline','origin')}
        observations = {}
        with zipfile.ZipFile(io.BytesIO(receipt_zip)) as z:
            require(len(z.infolist()) == len(expected) and set(z.namelist()) == expected)
            require(all(i.file_size <= 8192 for i in z.infolist()))
            for p in ('source','restore'):
                docs = {}
                for name in ('attempt','baseline','origin'):
                    member = f'{p}/{name}.json'
                    raw = z.read(member)
                    require(hashlib.sha256(raw).hexdigest() ==
                            ledger['artifacts']['cloud-receipts/'+member]['sha256'])
                    docs[name] = object_bytes(raw)
                attempt, baseline, origin = (docs[n] for n in ('attempt','baseline','origin'))
                require(attempt['purpose'] == p and attempt['sdk_calls'] == 12 and
                    attempt['COMMIT_calls'] == 0 and attempt['phase'] == 'rollback_transaction' and
                    attempt['outcome'] == 'ORIGIN_READER_AND_FN_PROFILE_VERIFIED_TEMP_CONTEXT_ROLLED_BACK')
                require(all(attempt[k] is True for k in ('origin_observed','baseline_restored','rollback_ack')) and
                    attempt['begin_resume_used'] is True and
                    attempt['permanent_membership_changed'] is False and attempt['member_rows_read'] is False and
                    'rollback_unknown' not in attempt and 'failure_kind' not in attempt)
                database = 'skinanalysis' if p == 'source' else 'skinanalysis_withdrawal_restore_20261014'
                oid = 16412 if p == 'source' else 23685
                require(baseline['actor'] == baseline['session_role'] == 'skinadmin' and
                    baseline['database'] == database and baseline['primary'] is True and
                    baseline['function_sha256'] == FN_SHA and
                    baseline['function_owner'] == 'miray_app_withdrawal_origin_owner' and
                    baseline['function_definer'] is True and baseline['function_language'] == 'sql' and
                    baseline['function_config'] == ['search_path=pg_catalog'])
                require(all(baseline[k] is True for k in ('role_restricted','admin_authority',
                    'set_absent','usage_absent','explicit_self_membership_absent')))
                require(origin['reader_role'] == ROLES[p] and origin['database_oid'] == oid and
                    type(origin['database_oid']) is int and origin['in_recovery'] is False and
                    type(origin['cluster_identifier']) is str and
                    hashlib.sha256(origin['cluster_identifier'].encode()).hexdigest() == source_identity_sha256)
                observations[p] = (origin['cluster_identifier'],oid)
        require(observations['source'] != observations['restore'])
        result = dict(kind='ACTUAL_DB_AND_TEST_KEY_EVIDENCE_CHAIN_AUDIT',
            DB_origin_reader_pair_verified=True, key_possession_verified=False,
            signed_database_authority_verified=False, role_credentials_authenticated=False,
            runtime_registered=False, whole_erasure_verified=False,
            next_required='protected_TEST_key_provision_and_possession_verification')
        if key_receipt is not None:
            require(type(key_plan) is dict and
                key_plan['origin_evidence_sha256'] == hashlib.sha256(origin_ledger).hexdigest())
            verify_keys(key_receipt, artifact_sha256=key_receipt_sha256, plan=key_plan)
            result['key_possession_verified'] = True
            result['next_required'] = 'signed_database_authority_binding_and_role_authentication'
        return result
    except Exception:
        raise ValueError('withdrawal actual evidence chain unconfirmed') from None
