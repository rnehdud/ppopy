"""Reviewed literal member SELECT templates, never a result/authority cache.

Origin/role proof is evaluated anew in the same statement as each SELECT.
Keep mutations (including SELECT-invoked completion functions) out of this list.
"""
# Join facts that must describe the *same* current bearer in one statement.
# READ COMMITTED gives a fresh view on the second execution (no result cache).
SESSION_RESTORE_SQL = """SELECT p.participant_id::text AS participant_id, a.account_ref,
    p.accepted_notice_versions->>'sensitive_information' AS notice_version,
    current_setting('transaction_isolation') AS transaction_isolation
    FROM service.participant_session p
    JOIN service.app_account_participant m USING(participant_id)
    JOIN identity.app_account a USING(account_ref)
    WHERE p.token_digest=pg_catalog.decode(:digest,'hex') AND p.expires_at>clock_timestamp()
    AND a.state='ACTIVE' AND p.age_gate=:age_gate
    AND p.accepted_notice_versions->>'service_terms'=:terms
    AND p.accepted_notice_versions->>'general_personal_information'=:general
    AND p.accepted_notice_versions->>'sensitive_information'=:sensitive"""

SESSION_HISTORY_CLAUSE = " AND p.accepted_notice_versions->>'history_storage'=:history"

READ_TEMPLATES = frozenset((
    ("account", SESSION_RESTORE_SQL),
    ("account", SESSION_RESTORE_SQL + SESSION_HISTORY_CLAUSE),
    ('account', "SELECT p.accepted_notice_versions->>'sensitive_information' AS notice_version\n               FROM service.app_account_participant m\n               JOIN service.participant_session p USING(participant_id)\n               JOIN identity.app_account a USING(account_ref)\n               WHERE m.participant_id=CAST(:participant_id AS uuid)\n                 AND p.expires_at>clock_timestamp() AND a.state='ACTIVE'"),
    ('loop_write', 'SELECT account_ref,feature,status,\n            created_at::text AS created_at,settled_at::text AS settled_at\n            FROM service.app_quota_usage WHERE operation_ref=:operation'),
    ('loop_write', 'SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:ref'),
    ('account', 'SELECT service.lock_active_app_history_participant(\n               :account_ref,CAST(:participant_id AS uuid)) AS locked'),
    ('account', 'SELECT consent_ref,policy,notice_version,status,granted_at::text AS granted_at,ended_at::text AS ended_at,\n                      granted_at<=clock_timestamp() AS effective\n               FROM service.app_history_consent WHERE account_ref=:account_ref\n               ORDER BY granted_at,consent_ref FOR UPDATE'),
    ('loop_reserve', 'SELECT service.lock_active_app_history_participant(\n               :account_ref,CAST(:participant_id AS uuid)) AS locked'),
    ('loop_reserve', "SELECT p.accepted_notice_versions->>'service_terms' AS service_terms,\n                      p.accepted_notice_versions->>'general_personal_information' AS general_privacy\n               FROM service.participant_session p\n               WHERE p.participant_id=CAST(:participant_id AS uuid)\n                 AND p.expires_at>clock_timestamp()"),
    ('loop_read', 'SELECT q.operation_ref,q.created_at::text AS started_at\n        FROM service.app_quota_usage q\n        JOIN care_sensitive.app_history_record r ON r.record_ref=(\'sha256:\'||encode(sha256(convert_to(\n            \'["kb-choice-session-v1","\'||q.account_ref||\'","\'||r.consent_ref||\'","\'||q.operation_ref||\'"]\',\n            \'UTF8\')),\'hex\')) AND r.account_ref=q.account_ref\n        JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)\n        WHERE q.feature=\'routine_review\' AND q.status=\'reserved\' AND q.account_ref=:account\n          AND r.consent_ref=:consent AND r.category=\'questionnaire\' AND e.scope=\'admission\'\n          AND e.kind=\'miray_original_loop_entry_admission\' AND e.store_contract_sha256=:store\n          AND ((r.state=\'ACTIVE\' AND r.delete_after IS NULL) OR (r.state=\'PENDING_DELETE\' AND r.delete_after>clock_timestamp()))\n        ORDER BY q.created_at DESC,q.operation_ref DESC LIMIT 20'),
    ('loop_reserve', 'SELECT a.subscription_ref,h.effective_at,h.entitlement::text AS entitlement\n               FROM service.app_subscription_account a\n               JOIN service.app_subscription_head h USING(subscription_ref)\n               WHERE a.account_ref=:account_ref\n               ORDER BY h.effective_at DESC,a.subscription_ref'),
    ('loop_reserve', 'SELECT allocation_ref,plan,period_kind,max_units\n                       FROM service.app_quota_allocation\n                       WHERE account_ref=:account_ref AND feature=:feature AND source_ref=:source_ref'),
    ('loop_reserve', "SELECT count(*) FILTER (WHERE status IN ('reserved','completed'))::integer AS used,\n                              count(*) FILTER (WHERE status='reserved')::integer AS pending\n                       FROM service.app_quota_usage\n                       WHERE account_ref=:account_ref AND allocation_ref=:allocation_ref AND feature=:feature"),
    ('loop_reserve', 'SELECT service.guard_kb_choice_reservation(:account,CAST(:participant AS uuid),\n            :consent,:op,CAST(:revision AS integer),:store,:notice,:terms,:general,:sensitive) AS admitted'),
    ('loop_read', 'SELECT account_ref,feature,status,\n            created_at::text AS created_at,settled_at::text AS settled_at\n            FROM service.app_quota_usage WHERE operation_ref=:operation'),
    ('account', "SELECT p.accepted_notice_versions->>'service_terms' AS service_terms,\n                          p.accepted_notice_versions->>'general_personal_information' AS general_personal_information,\n                          p.accepted_notice_versions->>'sensitive_information' AS sensitive_information,\n                          p.accepted_notice_versions->>'history_storage' AS history_storage,\n                          p.age_gate\n                   FROM service.participant_session p\n                   WHERE p.participant_id=CAST(:participant_id AS uuid)"),
    ('account', "SELECT policy,notice_version,granted_at<=clock_timestamp() AS effective\n                   FROM service.app_history_consent WHERE account_ref=:account_ref\n                     AND status='ACTIVE' FOR UPDATE"),
    ('loop_write', "SELECT e.kind,e.decision_ref,\n            r.first_collected_at::text AS first_collected_at,r.delete_after::text AS delete_after,\n            COALESCE((SELECT jsonb_agg(jsonb_build_array(p.parent_ref,p.parent_kind)\n                ORDER BY p.parent_ref,p.parent_kind) FROM (\n                    SELECT parent_ref,parent_kind FROM care_sensitive.app_closed_loop_parent\n                    WHERE child_ref=e.record_ref ORDER BY parent_ref,parent_kind LIMIT :limit\n                ) p),'[]'::jsonb)::text AS parent_links\n            FROM care_sensitive.app_closed_loop_event e JOIN care_sensitive.app_history_record r USING(record_ref)\n            WHERE e.record_ref=:ref AND r.account_ref=:account AND r.consent_ref=:consent"),
    ('loop_write', "SELECT r.record_ref,r.account_ref,r.consent_ref,r.category,\n            r.first_collected_at::text AS first_collected_at,r.delete_after::text AS delete_after,\n            r.state,r.encryption_key_ref,e.scope,e.kind,e.binding_sha256,\n            e.crypto_contract_sha256,e.store_contract_sha256,\n            e.sealed_collected_at::text AS sealed_collected_at,e.sealed_delete_after::text AS sealed_delete_after,octet_length(r.payload_ciphertext) AS ciphertext_size,CASE WHEN octet_length(r.payload_ciphertext)<=16384 THEN encode(r.payload_ciphertext,'hex') ELSE NULL END AS ciphertext\n            FROM care_sensitive.app_history_record r JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)\n            WHERE r.record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb)))\n              AND r.account_ref=:account AND r.consent_ref=:consent"),
    ('loop_reserve', 'SELECT state FROM identity.app_account WHERE account_ref=:account_ref'),
    ('loop_reserve', 'SELECT allocation_ref,plan,period_kind,max_units\n                   FROM service.app_quota_allocation\n                   WHERE account_ref=:account_ref AND feature=:feature AND source_ref=:source_ref'),
    ('loop_reserve', 'SELECT account_ref,feature,status,allocation_ref\n                   FROM service.app_quota_usage\n                   WHERE operation_ref=:operation_ref'),
    ('loop_reserve', "SELECT count(*)::integer AS used FROM service.app_quota_usage\n                   WHERE account_ref=:account_ref AND allocation_ref=:allocation_ref\n                     AND feature=:feature AND status IN ('reserved','completed')"),
    ('loop_read', 'SELECT q.operation_ref,r.record_ref,r.first_collected_at::text AS collected_at\n        FROM service.app_quota_usage q JOIN care_sensitive.app_history_record r ON\n            r.record_ref=(\'sha256:\' || encode(sha256(convert_to(\n              \'["poppy-kb-choice-result-v1","\' || q.account_ref || \'","\' || r.consent_ref || \'","\' ||\n              q.operation_ref || \'"]\',\'UTF8\')),\'hex\')) AND r.account_ref=q.account_ref\n        JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)\n        JOIN care_sensitive.app_history_record a ON a.record_ref=(\'sha256:\' || encode(sha256(convert_to(\n              \'["kb-choice-admission-v1","\' || q.account_ref || \'","\' || r.consent_ref || \'","\' ||\n              q.operation_ref || \'"]\',\'UTF8\')),\'hex\')) AND a.account_ref=q.account_ref AND a.consent_ref=r.consent_ref\n        JOIN care_sensitive.app_loop_envelope_record ae ON ae.record_ref=a.record_ref\n        WHERE a.category=\'questionnaire\' AND ae.scope=\'admission\' AND ae.kind=\'miray_original_loop_entry_admission\'\n          AND ae.store_contract_sha256=:store AND ((a.state=\'ACTIVE\' AND a.delete_after IS NULL) OR\n               (a.state=\'PENDING_DELETE\' AND a.delete_after>clock_timestamp()))\n          AND q.account_ref=:account AND r.consent_ref=:consent AND q.feature=\'routine_review\' AND q.status=\'completed\'\n          AND r.category=\'personalized_result\' AND e.scope=\'routine_result\'\n          AND e.kind=\'app_routine_result_delivery\' AND e.store_contract_sha256=:store\n          AND ((r.state=\'ACTIVE\' AND r.delete_after IS NULL) OR\n               (r.state=\'PENDING_DELETE\' AND r.delete_after>clock_timestamp()))\n         ORDER BY r.first_collected_at DESC,r.record_ref DESC LIMIT :limit'),
))

# Exact repository bookkeeping SELECTs whose returned values are unused.
# Folding their source/role proof does not remove their locks or deadlines.
# Business writes and quota/completion functions are deliberately absent.
STATEMENT_TEMPLATES = frozenset(
    (purpose, sql)
    for purpose in ('account','loop_read','loop_write','loop_reserve')
    for sql in (
        "SELECT set_config('lock_timeout',:lock_wait,true),set_config('statement_timeout',:statement_wait,true)",
        "SELECT pg_advisory_xact_lock(hashtextextended(:key,0))",
        "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
    )
)
