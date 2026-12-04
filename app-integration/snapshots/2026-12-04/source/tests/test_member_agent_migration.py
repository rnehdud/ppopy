from test_kb_atomic_code_policy import local_endpoint, scoped_case, review, worker, public_vault, public_member, postgres17
from pathlib import Path
import pytest
from tools.p3_a04_migration import split_sql_statements

pytestmark=pytest.mark.usefixtures('postgres17')

def test_non_superuser_migration_leaves_only_non_inheriting_creator_admin(local_endpoint):
    h,*_=local_endpoint
    db=h.db
    db.execute('BEGIN')
    try:
        db.execute('CREATE ROLE agent_migration_executor CREATEROLE NOINHERIT NOSUPERUSER')
        db.execute('GRANT USAGE,CREATE ON SCHEMA service,care_sensitive TO agent_migration_executor WITH GRANT OPTION')
        db.execute('GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA service,care_sensitive TO agent_migration_executor WITH GRANT OPTION')
        db.execute('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA service,care_sensitive TO agent_migration_executor WITH GRANT OPTION')
        db.execute('SET LOCAL ROLE agent_migration_executor')
        assert db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()['rolsuper'] is False
        for sql in split_sql_statements((Path(__file__).resolve().parents[1]/'db/app/0105_app_agent_routine_patch_review.sql').read_text()):db.execute(sql)
        db.execute('RESET ROLE')
        row=db.execute("SELECT has_schema_privilege('miray_app_agent_patch_owner','service','CREATE') AS creates,has_table_privilege('miray_app_loop_envelope_writer','service.app_routine_portfolio','UPDATE') AS writes").fetchone()
        assert row=={'creates':False,'writes':False}
        rows=db.execute("SELECT pg_get_userbyid(member) AS member,grantor,admin_option,inherit_option,set_option FROM pg_auth_members WHERE roleid=(SELECT oid FROM pg_roles WHERE rolname='miray_app_agent_patch_owner') OR member=(SELECT oid FROM pg_roles WHERE rolname='miray_app_agent_patch_owner')").fetchall()
        assert rows==[{'member':'agent_migration_executor','grantor':10,'admin_option':True,'inherit_option':False,'set_option':False}]
    finally:db.execute('ROLLBACK')


def test_operating_writer_has_only_guarded_execute_and_legacy_is_revoked(local_endpoint):
    h,*_=local_endpoint
    db=h.db
    root=Path(__file__).resolve().parents[1]
    db.execute('BEGIN')
    try:
        db.execute('CREATE ROLE miray_public_loop_writer LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        db.execute('GRANT USAGE ON SCHEMA service TO miray_public_loop_writer')
        for sql in split_sql_statements((root/'db/app/0105_app_agent_routine_patch_review.sql').read_text()):db.execute(sql)
        fn='service.apply_app_agent_routine_patch(text,uuid,text,text,text,text,bigint,jsonb,jsonb,text,text,text,text,text)'
        assert db.execute('SELECT has_function_privilege(%s,%s,\'EXECUTE\') AS allowed',('miray_public_loop_writer',fn)).fetchone()['allowed'] is False
        for sql in split_sql_statements((root/'db/app/0106_app_agent_public_writer_execution_review.sql').read_text()):db.execute(sql)
        for role,expected in [('miray_public_loop_writer',True),('miray_app_loop_envelope_writer',False)]:
            assert db.execute('SELECT has_function_privilege(%s,%s,\'EXECUTE\') AS allowed',(role,fn)).fetchone()['allowed'] is expected
        assert db.execute("SELECT has_table_privilege('miray_public_loop_writer','service.app_routine_portfolio','UPDATE') AS allowed").fetchone()['allowed'] is False
        assert db.execute("SELECT count(*) AS n FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname='miray_public_loop_writer')").fetchone()['n']==0
        db.execute('SET LOCAL ROLE miray_public_loop_writer')
        # No valid account/consent/audit: executable function still refuses all writes.
        assert db.execute("SELECT service.apply_app_agent_routine_patch('invalid','00000000-0000-0000-0000-000000000000','invalid','invalid','invalid','invalid',0,'{}'::jsonb,'{}'::jsonb,'invalid','invalid','invalid','invalid','invalid') AS applied").fetchone()['applied'] is False
    finally:db.execute('ROLLBACK')
