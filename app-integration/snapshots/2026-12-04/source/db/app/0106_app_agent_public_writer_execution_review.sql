-- Bind the guarded routine write to the operating, non-inheriting writer.
-- No direct table write, membership, owner, function body or PUBLIC grant changes.
GRANT EXECUTE ON FUNCTION service.apply_app_agent_routine_patch(text,uuid,text,text,text,text,bigint,jsonb,jsonb,text,text,text,text,text) TO miray_public_loop_writer;
REVOKE EXECUTE ON FUNCTION service.apply_app_agent_routine_patch(text,uuid,text,text,text,text,bigint,jsonb,jsonb,text,text,text,text,text) FROM miray_app_loop_envelope_writer;
