"""One-shot review verification for the existing local synthetic development DB.
Never downgrade the existing development DB. Scratch DB is always unique and removed.
"""
import os, sys, getpass, subprocess, uuid
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timezone
import psycopg
from psycopg import sql
from sqlalchemy.engine import URL
from alembic import command
from alembic.config import Config
from backend.tests import postgres_smoke as smoke, postgres_concurrency as concurrency, postgres_recovery as recovery, postgres_backup_restore as backup
from backend.database.models import Base
ROOT=Path(__file__).resolve().parents[2]
HEAD='0006_independent_closeout'; BASELINE='2c9dc95b4cdf'
ROLES=('chmod777_app','chmod777_worker','postgres','chmod777_migration')

def check(ok,label):
    if not ok: raise RuntimeError(label)
    print('PASS:',label,flush=True)

def main():
    if input('Stop API/workers. Confirm this is ONLY local synthetic chmod777_dev by typing YES: ')!='YES': raise SystemExit("Verification cancelled")
    from backend.security.container_secrets import checked_key
    checked_key(os.getenv('CONTAINER_SECRET_KEY'))
    print('Running automated tests (may take a few minutes)...',flush=True)
    test_run=subprocess.run([sys.executable,'-m','pytest','-q','backend/tests'],cwd=ROOT,capture_output=True,text=True)
    print(test_run.stdout,flush=True)
    if test_run.stderr: print(test_run.stderr,flush=True)
    test_run.check_returncode()
    import re
    match=re.search(r'(\d+ passed[^\n]*)',test_run.stdout)
    test_summary=match.group(1) if match else 'pytest exited 0'
    passwords={role:getpass.getpass('Password for '+role+': ') for role in ROLES}
    def conn(role,db='chmod777_dev'):
        return psycopg.connect(host='127.0.0.1',port=5432,user=role,password=passwords[role],dbname=db,connect_timeout=5,autocommit=True)
    def migrate(db,action,rev=None):
        cfg=Config(str(ROOT/'backend/alembic.ini'))
        url=URL.create('postgresql+psycopg',username='chmod777_migration',password=passwords['chmod777_migration'],host='127.0.0.1',port=5432,database=db)
        old=os.environ.get('DATABASE_URL')
        os.environ['DATABASE_URL']=url.render_as_string(hide_password=False)
        try:
            if rev is None: action(cfg)
            else: action(cfg,rev)
        finally:
            if old is None: os.environ.pop('DATABASE_URL',None)
            else: os.environ['DATABASE_URL']=old
    scratch='chmod777_review_'+uuid.uuid4().hex[:12]
    try:
        for role in ROLES:
            db='postgres' if role=='postgres' else 'chmod777_dev'
            with conn(role,db) as c: check(c.execute('SELECT current_user,current_database()').fetchone()==(role,db),'database identity '+role)
        with conn('chmod777_migration') as c:
            check(c.execute('SELECT version_num FROM alembic_version').fetchone()[0] in (BASELINE,'0003_review','0004_completion','0005_final_independent',HEAD),'expected development revision')
            check(c.execute("SELECT count(*) FROM jobs WHERE state IN ('pending','running')").fetchone()[0]==0,'no unfinished development jobs')
        # Full PostgreSQL migration lifecycle only on a uniquely named disposable database.
        with conn('postgres','postgres') as admin:
            print('Temporary migration database:', scratch, flush=True)
            admin.execute(sql.SQL('CREATE DATABASE {} OWNER chmod777_migration').format(sql.Identifier(scratch)))
            try:
                admin.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC').format(sql.Identifier(scratch)))
                migrate(scratch,command.upgrade,BASELINE)
                migrate(scratch,command.upgrade,'head')
                with conn('chmod777_migration',scratch) as c:
                    check(c.execute('SELECT count(*) FROM os_templates').fetchone()[0]==13,'13 seeded templates on PostgreSQL')
                migrate(scratch,command.downgrade,BASELINE)
                migrate(scratch,command.upgrade,'head')
                migrate(scratch,command.check)
                check(True,'PostgreSQL upgrade/downgrade/reapply and metadata comparison')
            finally:
                admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(scratch)))
                print('Temporary migration database removed.', flush=True)
        # Backup current synthetic database before changing it. Archive stays local and private.
        # Existing user approved running the local drill; no destructive downgrade of development.
        with conn('chmod777_migration') as c:
            revision=c.execute('SELECT version_num FROM alembic_version').fetchone()[0]
            prior_wallets=c.execute('SELECT count(*),coalesce(sum(balance_milli),0) FROM mock_wallets').fetchone() if revision=='0004_completion' else None
        if revision!=HEAD:
            from tempfile import TemporaryDirectory
            # A pre-upgrade dump is retained only while applying the migration; migration is transactional.
            with TemporaryDirectory(prefix='chmod777_pre_review_') as temp:
                dump=Path(temp)/'before.dump'
                backup.cli('pg_dump',passwords['chmod777_migration'],'-F','c','-f',dump,'-d','chmod777_dev')
                check(dump.stat().st_size>0,'pre-upgrade synthetic backup created')
                migrate('chmod777_dev',command.upgrade,'head')
        with conn('postgres') as c:
            with c.transaction():
                c.execute((ROOT/'backend/database/review-dev-grants.sql').read_text())
        with conn('chmod777_migration') as c:
            check(c.execute('SELECT version_num FROM alembic_version').fetchone()==(HEAD,),'new development revision '+HEAD)
            server_version=c.execute('SHOW server_version').fetchone()[0]
            print('PostgreSQL server:',server_version,flush=True)
            actual={r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
            check(actual==set(Base.metadata.tables)|{'alembic_version'},'development tables match models')
            check(c.execute("SELECT count(*) FROM resources WHERE kind='container' AND config::jsonb ? 'environment'").fetchone()[0]==0,'no plaintext legacy container environment configuration')
            if prior_wallets is not None:
                count,total=c.execute('SELECT count(*),coalesce(sum(balance_milli),0) FROM mock_wallets').fetchone()
                check(count==prior_wallets[0] and total==prior_wallets[1]+count*900000,'existing synthetic wallet credit delta preserved')
            # Confirm persistent encryption key matches all migrated tokens without displaying plaintext.
            from types import SimpleNamespace as NS
            from backend.security.container_secrets import resolve_environment
            for rid,owner,config in c.execute("SELECT id,owner_id,config FROM resources WHERE kind='container' AND config::jsonb ? 'environment_encrypted'"):
                resolve_environment(os.environ['CONTAINER_SECRET_KEY'],NS(owner_id=owner,resource_id=rid,operation='create'),NS(owner_id=owner,id=rid,kind='container',config=config))
            check(True,'persistent container key opens tenant-bound synthetic envelopes')
        with conn('chmod777_worker') as c:
            for field in ('password_hash','mfa_encrypted','mfa_pending_encrypted','email','email_verification_hash'):
                try: c.execute(sql.SQL('SELECT {} FROM users LIMIT 1').format(sql.Identifier(field))).fetchall()
                except psycopg.errors.InsufficientPrivilege: check(True,'worker denied '+field)
                else: raise RuntimeError('Worker can read credential field '+field)
            check(c.execute("SELECT has_column_privilege(current_user,'users','id','SELECT'),has_column_privilege(current_user,'users','status','SELECT')").fetchone()==(True,True),'worker can read minimal user identity/status')
        with conn('chmod777_app') as c:
            c.execute('SELECT resource_id,state,engine_ref FROM public.mock_runtime_state LIMIT 1').fetchall()
            check(c.execute("""SELECT has_table_privilege(current_user,'public.mock_runtime_state','SELECT'),
                has_any_column_privilege(current_user,'public.mock_runtime_state','INSERT'),
                has_any_column_privilege(current_user,'public.mock_runtime_state','UPDATE'),
                has_table_privilege(current_user,'public.mock_runtime_state','DELETE'),
                has_table_privilege(current_user,'public.mock_runtime_state','TRUNCATE')""").fetchone()==(True,False,False,False,False),'app can read mock runtime; cannot mutate it')
            check(c.execute("SELECT has_table_privilege(current_user,'usage_events','INSERT'),has_table_privilege(current_user,'worker_heartbeats','UPDATE'),has_table_privilege(current_user,'audit_logs','DELETE'),has_table_privilege(current_user,'mock_debits','DELETE'),has_table_privilege(current_user,'password_reset_tokens','DELETE'),has_table_privilege(current_user,'rate_buckets','DELETE')").fetchone()==(False,False,False,False,True,True),'app cannot emit usage or forge worker health; only ephemeral retention deletions')
        with conn('chmod777_worker') as c:
            check(c.execute("SELECT has_table_privilege(current_user,'worker_heartbeats','INSERT'),has_table_privilege(current_user,'auth_sessions','DELETE'),has_table_privilege(current_user,'audit_logs','DELETE')").fetchone()==(True,False,False),'restricted worker heartbeat writer; no session or audit deletion')
        with conn('postgres') as c:
            c.execute('SET ROLE chmod777_billing_consumer')
            try:
                c.execute('SELECT event_id FROM billing_delivery LIMIT 1').fetchall()
                c.execute('SELECT id,source_sequence FROM usage_events LIMIT 1').fetchall()
                check(c.execute("SELECT has_table_privilege(current_user,'billing_delivery','INSERT'),has_table_privilege(current_user,'usage_events','UPDATE'),has_column_privilege(current_user,'users','password_hash','SELECT')").fetchone()==(True,False,False),'private billing consumer may acknowledge only; no credentials or event mutation')
            finally: c.execute('RESET ROLE')
        def lookup(prompt): return passwords[prompt.strip().removeprefix('Password for ').removesuffix(':')]
        smoke.getpass=lookup;backup.getpass=SimpleNamespace(getpass=lookup);backup.input=lambda _: 'YES'
        for test in (smoke.run,concurrency.run,recovery.run): test()
        # PostgreSQL-specific review scenarios using limited app and worker roles.
        from backend.tests.postgres_review_features import run
        run(passwords)
        from backend.tests.postgres_completion import run as completion_run
        completion_run(passwords)
        from backend.tests.postgres_final_independent import run as final_run
        final_run(passwords)
        from backend.tests.postgres_independent_closeout import run as closeout_run
        closeout_run(passwords)
        # Restore probes require a synthetic remote-session row created above.
        backup.main()
    finally:
        passwords.clear()
    previous=ROOT/'backend/final-local-evidence.md'
    archived=ROOT/'backend/evidence/0005-developer-postgresql-summary.md'
    if previous.exists() and previous.read_text(encoding='utf-8').startswith('# Review verification — 0005_final_independent') and not archived.exists():
        archived.parent.mkdir(parents=True,exist_ok=True)
        archived.write_bytes(previous.read_bytes())
    (ROOT/'backend/final-local-evidence.md').write_text('# Review verification — 0006_independent_closeout\n\nUTC: '+datetime.now(timezone.utc).isoformat()+'\n\n- pytest review suite: '+test_summary+'\n- PostgreSQL server: '+server_version+'\n- PostgreSQL migration drill and new development revision: passed\n- PostgreSQL credential-column denial: passed\n- PostgreSQL smoke, concurrency, recovery, backup/restore: passed\n- PostgreSQL review feature and completion checks (typed resize, cancellation, container, admin billing): passed\n- PostgreSQL final independent checks (email verification/reset, secret storage, pricing quote/version): passed\n- PostgreSQL closeout (async legacy configuration, concurrent duplicate/cancel/failure rollback, history pagination, periodic maintenance, local SMTP/admin reset, anonymization, worker health): passed\n\nSynthetic/mock providers only. Real deployment, Member 2 template IDs/metadata and Member 4 billing engine remain subject to integration review.\n',encoding='utf-8')
    print('REVIEW LOCAL VERIFICATION PASSED — MOCK PROVIDERS ONLY')
    print('STOP before commit/push/PR; review evidence and remaining gates.')
    subprocess.run(['git','status','--short'],cwd=ROOT,check=True)
if __name__=='__main__':
    try: main()
    except Exception as exc:
        orig=getattr(exc,'orig',exc)
        print('VERIFICATION FAILED:',type(exc).__name__,'SQLSTATE:',getattr(orig,'sqlstate',None))
        # Print only a safe, narrowly allowlisted privilege diagnostic, never SQL parameters or connection URLs.
        import re
        primary=getattr(getattr(orig,'diag',None),'message_primary',None)
        if getattr(orig,'sqlstate',None)=='42501' and isinstance(primary,str) and re.fullmatch(r'permission denied for (?:table|relation|schema|sequence|database|column) [A-Za-z0-9_ ."-]+',primary):
            print('Database permission diagnostic:',primary,flush=True)
        if isinstance(exc,RuntimeError): print(str(exc))
        sys.exit(1)
