"""Literal quota batches. Locks precede snapshots; no cached entitlement facts."""

QUOTA_LOCKS_SQL = """WITH operation_lock AS MATERIALIZED (
    SELECT pg_advisory_xact_lock(hashtextextended(:operation_key,0))
), quota_lock AS MATERIALIZED (
    SELECT pg_advisory_xact_lock(hashtextextended(:quota_key,0)) FROM operation_lock
) SELECT count(*)::integer AS locked FROM quota_lock"""

MEMBER_NOTICES_SQL = """WITH locked AS MATERIALIZED (
    SELECT service.lock_active_app_history_participant(
        :account_ref,CAST(:participant_id AS uuid)) AS admitted
) SELECT p.accepted_notice_versions->>'service_terms' AS service_terms,
    p.accepted_notice_versions->>'general_personal_information' AS general_privacy
    FROM locked CROSS JOIN service.participant_session p
    WHERE locked.admitted IS TRUE AND p.participant_id=CAST(:participant_id AS uuid)
      AND p.expires_at>clock_timestamp()"""

# Keep one row per subscription: an account can retain historical streams and
# aggregating their JSON into one cell could exceed Data API's row limit.
BOUND_SUBSCRIPTIONS_SQL = """SELECT a.subscription_ref,h.effective_at,h.entitlement::text AS entitlement
               FROM service.app_subscription_account a
               JOIN service.app_subscription_head h USING(subscription_ref)
               WHERE a.account_ref=:account_ref
               ORDER BY h.effective_at DESC,a.subscription_ref"""

MEMBER_SUBSCRIPTIONS_SQL = ("WITH member AS MATERIALIZED (" + MEMBER_NOTICES_SQL + """),
    subscriptions AS MATERIALIZED (
        SELECT s.* FROM member CROSS JOIN LATERAL (""" + BOUND_SUBSCRIPTIONS_SQL + """) s
    ) SELECT 'member' AS part,to_jsonb(m)::text AS payload FROM member m
    UNION ALL SELECT 'subscription',to_jsonb(s)::text FROM subscriptions s""")

# The reservation caller has already acquired its existing member/draft locks.
# Read state and subscription heads together without dropping that stronger guard.
ACCOUNT_SUBSCRIPTIONS_SQL = """WITH account AS MATERIALIZED (
    SELECT state FROM identity.app_account WHERE account_ref=:account_ref
), subscriptions AS MATERIALIZED (
    SELECT s.* FROM account CROSS JOIN LATERAL (""" + BOUND_SUBSCRIPTIONS_SQL + """) s
    WHERE account.state='ACTIVE'
) SELECT 'account' AS part,to_jsonb(a)::text AS payload FROM account a
UNION ALL SELECT 'subscription',to_jsonb(s)::text FROM subscriptions s"""

RESERVATION_STATE_SQL = """SELECT 'allocation' AS part,to_jsonb(a)::text AS payload
    FROM (SELECT allocation_ref,plan,period_kind,max_units FROM service.app_quota_allocation
        WHERE account_ref=:account_ref AND feature=:feature AND source_ref=:source_ref) a
    UNION ALL SELECT 'operation',to_jsonb(o)::text
    FROM (SELECT account_ref,feature,status,allocation_ref FROM service.app_quota_usage
        WHERE operation_ref=:operation_ref) o
    UNION ALL SELECT 'counts',jsonb_build_object(
        'used',count(*) FILTER (WHERE allocation_ref=:allocation_ref AND status IN ('reserved','completed'))::integer,
        'pending',count(*) FILTER (WHERE status='reserved')::integer)::text
    FROM service.app_quota_usage WHERE account_ref=:account_ref AND feature=:feature"""

QUOTA_PROJECTION_SQL = """WITH wanted AS MATERIALIZED (
    SELECT * FROM jsonb_to_recordset(CAST(:allocations AS jsonb))
        AS w(account_ref text,feature text,source_ref text,allocation_ref text)
) SELECT w.feature,
    (SELECT to_jsonb(a)::text FROM (
        SELECT allocation_ref,plan,period_kind,max_units FROM service.app_quota_allocation
        WHERE account_ref=w.account_ref AND feature=w.feature AND source_ref=w.source_ref
    ) a) AS allocation,
    (SELECT jsonb_build_object(
        'used',count(*) FILTER (WHERE status IN ('reserved','completed'))::integer,
        'pending',count(*) FILTER (WHERE status='reserved')::integer)::text
     FROM service.app_quota_usage WHERE account_ref=w.account_ref
       AND allocation_ref=w.allocation_ref AND feature=w.feature) AS counts
    FROM wanted w"""

INSERT_ALLOCATION_SQL = """INSERT INTO service.app_quota_allocation(
                       allocation_ref,account_ref,plan,feature,period_kind,source_ref,
                       starts_at,ends_at,max_units)
                   VALUES(:allocation_ref,:account_ref,:plan,:feature,:period_kind,:source_ref,
                       CAST(:starts_at AS timestamptz),CAST(:ends_at AS timestamptz),:max_units) ON CONFLICT (account_ref,feature,source_ref) DO NOTHING"""
INSERT_USAGE_SQL = """INSERT INTO service.app_quota_usage(
                   account_ref,operation_ref,allocation_ref,feature,status,created_at)
               VALUES(:account_ref,:operation_ref,:allocation_ref,:feature,'reserved',
                   CAST(:created_at AS timestamptz))"""

# Only these exact statements can share origin proof with a mutation. INSERT
# reads allowed_origin, so a mismatched DB/role cannot execute the write.
GUARDED_MUTATIONS = {
    ('loop_reserve', INSERT_ALLOCATION_SQL): """INSERT INTO service.app_quota_allocation(
        allocation_ref,account_ref,plan,feature,period_kind,source_ref,starts_at,ends_at,max_units)
        SELECT :allocation_ref,:account_ref,:plan,:feature,:period_kind,:source_ref,
            CAST(:starts_at AS timestamptz),CAST(:ends_at AS timestamptz),:max_units
        FROM allowed_origin ON CONFLICT (account_ref,feature,source_ref) DO NOTHING""",
    ('loop_reserve', INSERT_USAGE_SQL): """INSERT INTO service.app_quota_usage(
        account_ref,operation_ref,allocation_ref,feature,status,created_at)
        SELECT :account_ref,:operation_ref,:allocation_ref,:feature,'reserved',CAST(:created_at AS timestamptz)
        FROM allowed_origin""",
}
GUARDED_MUTATIONS[('loop_reserve', INSERT_ALLOCATION_SQL.replace(':max_units','NULL'))] = (
    GUARDED_MUTATIONS[('loop_reserve', INSERT_ALLOCATION_SQL)].replace(':max_units','NULL'))

QUOTA_READ_TEMPLATES = frozenset(('loop_reserve',sql) for sql in
    (QUOTA_LOCKS_SQL,MEMBER_NOTICES_SQL,RESERVATION_STATE_SQL,QUOTA_PROJECTION_SQL,
     MEMBER_SUBSCRIPTIONS_SQL,ACCOUNT_SUBSCRIPTIONS_SQL))
