-- Reviewed candidate only; not applied to an operating database by this file.
-- The existing encrypted result/audit and portfolio change share one transaction.
CREATE ROLE miray_app_agent_patch_owner NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT miray_app_agent_patch_owner TO CURRENT_USER WITH INHERIT FALSE, SET TRUE;
GRANT CREATE ON SCHEMA service TO miray_app_agent_patch_owner;
CREATE TABLE care_sensitive.app_agent_routine_patch (
    record_ref text PRIMARY KEY REFERENCES care_sensitive.app_history_record(record_ref) ON DELETE CASCADE,
    source_ref text NOT NULL UNIQUE REFERENCES care_sensitive.app_history_record(record_ref) ON DELETE CASCADE,
    before_revision bigint NOT NULL CHECK(before_revision>=0 AND before_revision<9007199254740991),
    after_revision bigint NOT NULL CHECK(after_revision=before_revision+1)
);
GRANT USAGE ON SCHEMA service,care_sensitive TO miray_app_agent_patch_owner;
GRANT EXECUTE ON FUNCTION service.lock_active_app_routine_result_consent(text,uuid,text,text,text,text) TO miray_app_agent_patch_owner;
GRANT SELECT(account_ref,contract_version,revision,payload),UPDATE(contract_version,revision,payload,updated_at)
    ON service.app_routine_portfolio TO miray_app_agent_patch_owner;
GRANT SELECT(record_ref,account_ref,consent_ref,category,state,first_collected_at,delete_after)
    ON care_sensitive.app_history_record TO miray_app_agent_patch_owner;
GRANT SELECT(record_ref,scope,kind,store_contract_sha256)
    ON care_sensitive.app_loop_envelope_record TO miray_app_agent_patch_owner;
GRANT SELECT(account_ref,operation_ref,feature,status) ON service.app_quota_usage TO miray_app_agent_patch_owner;
GRANT SELECT,INSERT ON care_sensitive.app_agent_routine_patch TO miray_app_agent_patch_owner;

CREATE FUNCTION service.apply_app_agent_routine_patch(
    account_id text, participant_id uuid, consent_id text, audit_ref text, original_ref text,
    operation_id text, expected_revision bigint, before_payload jsonb, after_payload jsonb,
    store_hash text, notice text, terms text, general text, sensitive text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE current_payload jsonb; current_revision bigint; changed integer;
BEGIN
    IF service.lock_active_app_routine_result_consent(account_id,participant_id,notice,terms,general,sensitive)
        IS DISTINCT FROM consent_id THEN RETURN false; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('app-history-end:'||account_id,0));
    PERFORM pg_advisory_xact_lock(hashtextextended('portfolio:'||account_id,0));
    IF audit_ref IS NULL OR original_ref IS NULL OR audit_ref=original_ref
        OR expected_revision IS NULL OR expected_revision<0 OR expected_revision>=9007199254740991
        OR after_payload->>'version' IS NULL OR after_payload->>'version' NOT IN ('1.2.0','1.3.0')
        OR jsonb_typeof(after_payload->'products') IS DISTINCT FROM 'array'
        OR jsonb_typeof(after_payload->'periods') IS DISTINCT FROM 'object'
        OR EXISTS(SELECT 1 FROM care_sensitive.app_agent_routine_patch WHERE record_ref=audit_ref OR source_ref=original_ref)
        THEN RETURN false; END IF;
    IF NOT EXISTS(SELECT 1 FROM service.app_quota_usage q WHERE q.account_ref=account_id
        AND q.operation_ref=operation_id AND q.feature='routine_review' AND q.status='completed') THEN RETURN false; END IF;
    IF NOT EXISTS(
        SELECT 1 FROM care_sensitive.app_history_record a
        JOIN care_sensitive.app_loop_envelope_record ae ON ae.record_ref=a.record_ref
        JOIN care_sensitive.app_history_record s ON s.record_ref=original_ref
        JOIN care_sensitive.app_loop_envelope_record se ON se.record_ref=s.record_ref
        WHERE a.record_ref=audit_ref AND a.account_ref=account_id AND s.account_ref=account_id
        AND a.consent_ref=consent_id AND s.consent_ref=consent_id
        AND a.category='personalized_result' AND s.category='personalized_result'
        AND ae.scope='routine_result' AND se.scope='routine_result'
        AND ae.kind='app_routine_result_delivery' AND se.kind='app_routine_result_delivery'
        AND ae.store_contract_sha256=store_hash AND se.store_contract_sha256=store_hash
        AND a.state=CASE WHEN a.delete_after IS NULL THEN 'ACTIVE' ELSE 'PENDING_DELETE' END
        AND s.state=CASE WHEN s.delete_after IS NULL THEN 'ACTIVE' ELSE 'PENDING_DELETE' END
        AND s.first_collected_at<=a.first_collected_at AND a.first_collected_at<=clock_timestamp()
        AND (a.delete_after IS NULL OR a.delete_after>clock_timestamp())
        AND (s.delete_after IS NULL OR s.delete_after>clock_timestamp())
        AND (s.delete_after IS NULL OR a.delete_after<=s.delete_after)
    ) THEN RETURN false; END IF;
    SELECT payload,revision INTO current_payload,current_revision
        FROM service.app_routine_portfolio WHERE account_ref=account_id FOR UPDATE;
    IF NOT FOUND OR current_revision<>expected_revision OR current_payload IS DISTINCT FROM before_payload THEN RETURN false; END IF;
    -- Trusted host verifies AEAD, approval, exact diff and catalog versions.
    -- SQL binds ownership, original lifetime, single-use audit and atomic CAS.
    UPDATE service.app_routine_portfolio SET payload=after_payload,
        contract_version=after_payload->>'version',revision=expected_revision+1,updated_at=clock_timestamp()
        WHERE account_ref=account_id AND revision=expected_revision;
    GET DIAGNOSTICS changed=ROW_COUNT;
    IF changed<>1 THEN RETURN false; END IF;
    INSERT INTO care_sensitive.app_agent_routine_patch(record_ref,source_ref,before_revision,after_revision)
        VALUES(audit_ref,original_ref,expected_revision,expected_revision+1);
    RETURN true;
END $$;
REVOKE ALL ON FUNCTION service.apply_app_agent_routine_patch(text,uuid,text,text,text,text,bigint,jsonb,jsonb,text,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service.apply_app_agent_routine_patch(text,uuid,text,text,text,text,bigint,jsonb,jsonb,text,text,text,text,text) TO miray_app_loop_envelope_writer;
ALTER FUNCTION service.apply_app_agent_routine_patch(text,uuid,text,text,text,text,bigint,jsonb,jsonb,text,text,text,text,text) OWNER TO miray_app_agent_patch_owner;
REVOKE CREATE ON SCHEMA service FROM miray_app_agent_patch_owner;
-- Remove our temporary SET membership; PostgreSQL retains its bootstrap-granted
-- creator ADMIN membership with both SET and INHERIT false.
REVOKE miray_app_agent_patch_owner FROM CURRENT_USER;
