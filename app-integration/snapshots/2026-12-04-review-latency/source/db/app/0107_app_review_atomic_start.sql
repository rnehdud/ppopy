-- Apply in one migration transaction. Only a new reservation created by the
-- calling transaction can receive its immutable, encrypted session record.
GRANT SELECT (xmin) ON service.app_quota_usage TO miray_app_loop_envelope_writer;
CREATE FUNCTION service.persist_reserved_review_session(
    p_account text, p_participant uuid, p_consent text, p_op text, p_revision integer,
    p_notice text, p_terms text, p_general text, p_sensitive text,
    p_store text, p_crypto text, p_key text, p_binding text,
    p_collected timestamptz, p_expiry timestamptz, p_bytes bytea
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
    root_ref text;
    purpose constant text := 'miray_original_loop_entry_admission';
BEGIN
    IF p_op IS NULL OR p_op !~ '^sha256:[0-9a-f]{64}$' OR p_consent IS NULL OR
       service.lock_active_app_routine_result_consent(p_account,p_participant,p_notice,p_terms,p_general,p_sensitive)
           IS DISTINCT FROM p_consent THEN RETURN false; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('portfolio:' || p_account,0));
    IF NOT EXISTS (SELECT 1 FROM service.app_routine_portfolio
                    WHERE account_ref=p_account AND revision=p_revision)
       OR NOT EXISTS (SELECT 1 FROM service.app_quota_usage
                    WHERE account_ref=p_account AND operation_ref=p_op AND feature='routine_review'
                      AND status='reserved' AND xmin=pg_current_xact_id()::xid)
       OR p_collected IS NULL OR p_collected>clock_timestamp()
       OR (p_expiry IS NOT NULL AND p_expiry<=clock_timestamp())
       OR p_bytes IS NULL OR octet_length(p_bytes)=0 THEN RETURN false; END IF;
    root_ref := 'sha256:' || encode(sha256(convert_to(
        '["kb-choice-session-v1","'||p_account||'","'||p_consent||'","'||p_op||'"]','UTF8')),'hex');
    IF p_binding IS DISTINCT FROM encode(sha256(convert_to(
        '["admission","'||root_ref||'","'||purpose||'",["'||p_op||'"]]','UTF8')),'hex')
       THEN RETURN false; END IF;
    INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,category,
        payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
        VALUES(root_ref,p_account,p_consent,'questionnaire',p_bytes,p_key,p_collected,p_expiry,
        CASE WHEN p_expiry IS NULL THEN 'ACTIVE' ELSE 'PENDING_DELETE' END);
    INSERT INTO care_sensitive.app_loop_envelope_record(record_ref,scope,kind,binding_sha256,
        crypto_contract_sha256,store_contract_sha256,sealed_collected_at,sealed_delete_after)
        VALUES(root_ref,'admission',purpose,p_binding,p_crypto,p_store,p_collected,p_expiry);
    RETURN true;
END $$;
REVOKE ALL ON FUNCTION service.persist_reserved_review_session(text,uuid,text,text,integer,text,text,text,text,text,text,text,text,timestamptz,timestamptz,bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service.persist_reserved_review_session(text,uuid,text,text,integer,text,text,text,text,text,text,text,text,timestamptz,timestamptz,bytea) TO miray_public_loop_worker_reserver;
ALTER FUNCTION service.persist_reserved_review_session(text,uuid,text,text,integer,text,text,text,text,text,text,text,text,timestamptz,timestamptz,bytea) OWNER TO miray_app_loop_envelope_writer;

-- Called after the quota operation/account locks. Recheck the portfolio and
-- dispose only live unsaved sessions. A later refusal rolls this back too.
CREATE FUNCTION service.prepare_new_review_reservation(
    p_account text, p_participant uuid, p_consent text, p_op text, p_revision integer,
    p_store text, p_notice text, p_terms text, p_general text, p_sensitive text
) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE previous_op text;
BEGIN
    IF p_consent IS NULL OR service.lock_active_app_routine_result_consent(
        p_account,p_participant,p_notice,p_terms,p_general,p_sensitive) IS DISTINCT FROM p_consent
        THEN RETURN 'changed'; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('portfolio:'||p_account,0));
    IF NOT EXISTS (SELECT 1 FROM service.app_routine_portfolio
          WHERE account_ref=p_account AND revision=p_revision)
       THEN RETURN 'changed'; END IF;
    IF EXISTS (SELECT 1 FROM service.app_quota_usage WHERE account_ref=p_account
            AND feature='routine_review' AND operation_ref=p_op) THEN RETURN 'existing'; END IF;
    FOR previous_op IN
        SELECT q.operation_ref FROM service.app_quota_usage q
        JOIN care_sensitive.app_history_record r ON r.record_ref='sha256:'||encode(sha256(convert_to(
            '["kb-choice-session-v1","'||p_account||'","'||p_consent||'","'||q.operation_ref||'"]','UTF8')),'hex')
        JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
        WHERE q.account_ref=p_account AND q.status='reserved' AND q.feature='routine_review'
          AND r.account_ref=p_account AND r.consent_ref=p_consent AND r.category='questionnaire'
          AND e.scope='admission' AND e.kind='miray_original_loop_entry_admission' AND e.store_contract_sha256=p_store
          AND ((r.state='ACTIVE' AND r.delete_after IS NULL) OR (r.state='PENDING_DELETE' AND r.delete_after>clock_timestamp()))
          AND NOT EXISTS (SELECT 1 FROM care_sensitive.app_history_record a WHERE a.record_ref='sha256:'||
              encode(sha256(convert_to('["kb-choice-admission-v1","'||p_account||'","'||p_consent||'","'||q.operation_ref||'"]','UTF8')),'hex'))
        ORDER BY q.operation_ref
    LOOP
        IF NOT pg_try_advisory_xact_lock(hashtextextended('quota-operation:'||previous_op,0)) THEN RETURN 'changed'; END IF;
        IF service.cancel_kb_choice_review(p_account,p_participant,p_consent,previous_op,
                p_store,p_notice,p_terms,p_general,p_sensitive) IS DISTINCT FROM true THEN RETURN 'changed'; END IF;
    END LOOP;
    RETURN 'prepared';
END $$;
REVOKE ALL ON FUNCTION service.prepare_new_review_reservation(text,uuid,text,text,integer,text,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service.prepare_new_review_reservation(text,uuid,text,text,integer,text,text,text,text,text)
    TO miray_public_loop_worker_reserver;
ALTER FUNCTION service.prepare_new_review_reservation(text,uuid,text,text,integer,text,text,text,text,text)
    OWNER TO miray_app_loop_envelope_writer;

-- VOLATILE deliberately takes a fresh SELECT snapshot AFTER acquiring the lock.
CREATE FUNCTION service.locked_review_portfolio_stamp(p_account text)
RETURNS TABLE(contract_version text,revision bigint,fingerprint text)
LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('portfolio:'||p_account,0));
    RETURN QUERY SELECT p.contract_version::text,p.revision,
        encode(sha256(convert_to(p.payload::text,'UTF8')),'hex')
        FROM service.app_routine_portfolio p WHERE p.account_ref=p_account;
END $$;
REVOKE ALL ON FUNCTION service.locked_review_portfolio_stamp(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service.locked_review_portfolio_stamp(text)
    TO miray_app_loop_envelope_reader,miray_app_loop_envelope_writer;
-- Installed public schemas use separate login roles for the same two invoker
-- operations. Local fixtures exercise the underlying envelope roles.
DO $$ BEGIN
    IF to_regrole('miray_public_loop_reader') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION service.locked_review_portfolio_stamp(text) TO miray_public_loop_reader;
    END IF;
    IF to_regrole('miray_public_loop_writer') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION service.locked_review_portfolio_stamp(text) TO miray_public_loop_writer;
    END IF;
END $$;
