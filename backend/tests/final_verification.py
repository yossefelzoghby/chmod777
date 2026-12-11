"""One local verification command. No Git write, network deployment or secrets on disk."""
import getpass
import subprocess
import sys
from types import SimpleNamespace
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]

def main():
    print('Development-only verification: stop the API and workers; synthetic records are retained.')
    if input('Type YES to run all checks on chmod777_dev: ').strip()!='YES':
        raise SystemExit('Cancelled before tests')
    subprocess.run([sys.executable,'-m','pip','check'],cwd=ROOT,check=True)
    subprocess.run([sys.executable,'-m','pytest','-q','backend/tests'],cwd=ROOT,check=True)
    passwords={role:getpass.getpass('Password for '+role+': ') for role in ('chmod777_app','chmod777_worker','postgres','chmod777_migration')}
    import psycopg
    from backend.tests import postgres_smoke as smoke,postgres_concurrency as concurrency,postgres_recovery as recovery,postgres_backup_restore as backup
    def lookup(prompt):
        role=prompt.strip().removeprefix('Password for ').removesuffix(':')
        return passwords[role]
    try:
        for role,pw in passwords.items():
            db='postgres' if role=='postgres' else 'chmod777_dev'
            with psycopg.connect(host='127.0.0.1',port=5432,dbname=db,user=role,password=pw,connect_timeout=5) as con:
                if con.execute('SELECT current_user,current_database()').fetchone()!=(role,db): raise RuntimeError('Unexpected database identity')
        with psycopg.connect(host='127.0.0.1',port=5432,dbname='chmod777_dev',user='chmod777_migration',password=passwords['chmod777_migration'],connect_timeout=5) as con:
            if con.execute('SELECT version_num FROM alembic_version').fetchone()!=('2c9dc95b4cdf',): raise RuntimeError('Unexpected migration revision')
        print('PASS: Four database identities and expected migration revision verified')
        smoke.getpass=lookup
        backup.getpass=SimpleNamespace(getpass=lookup)
        backup.input=lambda prompt:'YES'  # already explicitly confirmed above
        for test in (smoke.run,concurrency.run,recovery.run,backup.main):
            test()
    finally:
        passwords.clear()
    evidence=ROOT/'backend'/'final-local-evidence.md'
    evidence.write_text('# Local verification result\n\nUTC: '+datetime.now(timezone.utc).isoformat()+'\n\n- pip check: passed\n- pytest suite: passed\n- PostgreSQL role/revision preflight: passed\n- PostgreSQL smoke: passed\n- PostgreSQL concurrency: passed\n- PostgreSQL mock recovery: passed\n- PostgreSQL backup/restore: passed\n\nMock providers only. Real QEMU/Podman, real billing, real gateway, and deployment remain unverified. No credentials or private payloads recorded.\n',encoding='utf-8')
    print('ALL LOCAL VERIFICATION CHECKS PASSED — MOCK PROVIDERS ONLY')
    print('STOP: review integration gates before committing or pushing. No Git changes staged.')
    subprocess.run(['git','status','--short'],cwd=ROOT,check=True)

if __name__=='__main__':
    try: main()
    except Exception as exc:
        original=getattr(exc,'orig',exc)
        print('VERIFICATION FAILED:',type(exc).__name__,'SQLSTATE:',getattr(original,'sqlstate',None))
        print('Review the last test/check above. Do not share passwords or connection strings.')
        sys.exit(1)
