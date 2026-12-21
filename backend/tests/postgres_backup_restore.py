"""Local PostgreSQL backup/restore drill for synthetic chmod777_dev data.
Run from the repository root: python -m backend.tests.postgres_backup_restore
Stop API/workers during the drill to keep source data stable. No source writes.
"""
from collections import Counter
import getpass
import os
import re
from pathlib import Path
import subprocess
import tempfile
import uuid

import psycopg
from psycopg import sql

HOST, PORT = '127.0.0.1', 5432
SOURCE, OWNER = 'chmod777_dev', 'chmod777_migration'
BIN = Path(os.getenv('PG_BIN', r'C:\Program Files\PostgreSQL\18\bin'))
SUFFIX = '.exe' if os.name=='nt' else ''


def connect(user, password, database):
    return psycopg.connect(host=HOST, port=PORT, user=user, password=password,
                           dbname=database, connect_timeout=5, autocommit=True)


def cli(tool, password, *args):
    # Do not put passwords in command arguments or print them.
    env = os.environ.copy()
    env['PGPASSWORD'] = password
    env['PGCONNECT_TIMEOUT'] = '5'
    subprocess.run([str(BIN / (tool + SUFFIX)), '-h', HOST, '-p', str(PORT),
                    '-U', OWNER, '-w', *map(str, args)], env=env, check=True)


def snapshot(c):
    tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")]
    counts = {}
    for t in tables:
        counts[t] = c.execute(sql.SQL('SELECT count(*) FROM public.{}').format(sql.Identifier(t))).fetchone()[0]
    enforced = "p.conenforced" if c.info.server_version>=180000 else "TRUE"
    constraints = c.execute(f"""SELECT t.relname, p.conname, p.contype,
        pg_get_constraintdef(p.oid), p.convalidated, {enforced},
        p.condeferrable, p.condeferred, p.connoinherit
        FROM pg_constraint p JOIN pg_class t ON t.oid=p.conrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public'
        ORDER BY 1,2,3""").fetchall()
    indexes = c.execute("SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY 1,2").fetchall()
    revision = c.execute('SELECT version_num FROM public.alembic_version ORDER BY version_num').fetchall()
    columns = c.execute("""SELECT table_name, column_name, ordinal_position,
        data_type, udt_name, character_maximum_length, numeric_precision,
        numeric_scale, is_nullable, column_default, is_identity, is_generated
        FROM information_schema.columns WHERE table_schema='public'
        ORDER BY table_name, ordinal_position""").fetchall()
    return counts, constraints, indexes, revision, columns


def check(condition, message):
    if not condition:
        raise RuntimeError(message)
    print('PASS:', message, flush=True)


def show_diff(expected, actual, label):
    left, right = Counter(expected), Counter(actual)
    for row, count in sorted((left - right).items(), key=lambda pair: repr(pair[0])):
        print(f'ONLY IN SOURCE [{label}] x{count}: {row}', flush=True)
    for row, count in sorted((right - left).items(), key=lambda pair: repr(pair[0])):
        print(f'ONLY IN RESTORE [{label}] x{count}: {row}', flush=True)


# Only these five known VARCHAR enum checks may use the equivalent PG18
# array-cast renderings. Unknown expressions are compared byte-for-byte.
ENUM_CHECKS = {
    ('jobs', 'jobs_state_check'): 'state',
    ('resources', 'resources_kind_check'): 'kind',
    ('resources', 'resources_state_check'): 'state',
    ('users', 'users_role_check'): 'role',
    ('users', 'users_status_check'): 'status',
    ('remote_sessions','ck_remote_method'): 'method',
}


def canonical_enum(table, name, kind, definition):
    column = ENUM_CHECKS.get((table, name))
    if kind != 'c' or column is None:
        return definition
    values = re.findall(r"'([a-z_]+)'::character varying", definition)
    if not values:
        return definition
    # Accept only the two exact syntactic forms observed in the drill.
    raw = ', '.join(f"'{value}'::character varying" for value in values)
    cast = ', '.join(f"('{value}'::character varying)::text" for value in values)
    form_a = f'CHECK ((({column})::text = ANY ((ARRAY[{raw}])::text[])))'
    form_b = f'CHECK ((({column})::text = ANY (ARRAY[{cast}])))'
    if definition in (form_a, form_b):
        return ('varchar_enum_text_any', column, tuple(values))
    return definition


def signature(row):
    table, name, kind, definition, *flags = row
    return (table, None if kind == 'n' else name, kind,
            canonical_enum(table, name, kind, definition), *flags)


def compare_constraints(expected, actual):
    if Counter(expected) == Counter(actual):
        check(True, 'All table constraints match exactly')
        return
    if Counter(map(signature, expected)) != Counter(map(signature, actual)):
        show_diff(expected, actual, 'constraint')
        raise RuntimeError('Constraint definitions or enforcement flags differ')
    check(True, 'Constraint semantics, counts and enforcement flags match')
    print('NOTE: Only equivalent PG18 enum array casts or generated NOT NULL names differ.', flush=True)


def probe_restored_checks(c):
    # Only modify the disposable restored database, inside rollback-safe
    # transactions. An unexpected success raises inside the transaction.
    database = c.execute('SELECT current_database()').fetchone()[0]
    if not re.fullmatch(r'chmod777_restore_[0-9a-f]{12}', database):
        raise RuntimeError('Refusing constraint write probes outside temporary restore database')
    for (table, name), column in ENUM_CHECKS.items():
        row = c.execute(sql.SQL('SELECT id FROM public.{} LIMIT 1').format(
            sql.Identifier(table))).fetchone()
        if row is None:
            raise RuntimeError(f'Cannot probe {name}: no synthetic row exists')
        try:
            with c.transaction():
                c.execute(sql.SQL('UPDATE public.{} SET {} = %s WHERE id = %s').format(
                    sql.Identifier(table), sql.Identifier(column)), ('invalid_probe', row[0]))
                raise RuntimeError(f'{name} accepted an invalid value')
        except psycopg.errors.CheckViolation as exc:
            check(exc.diag.constraint_name == name,
                  f'Restored {name} rejects invalid value (SQLSTATE 23514)')


def compare_rows(expected, actual, label):
    if Counter(expected) != Counter(actual):
        show_diff(expected, actual, label)
    check(Counter(expected) == Counter(actual), f'All {label} match')


def main():
    for exe in ('pg_dump'+SUFFIX, 'pg_restore'+SUFFIX):
        if not (BIN / exe).is_file():
            raise RuntimeError(f'Missing {exe} in {BIN}')
    print('Use ONLY the local synthetic development database. Stop running API/workers first.')
    if input('Type YES to run the backup/restore drill: ').strip() != 'YES':
        return
    admin_pw = getpass.getpass('Password for postgres: ')
    owner_pw = getpass.getpass(f'Password for {OWNER}: ')
    target = 'chmod777_restore_' + uuid.uuid4().hex[:12]
    created = False
    with connect('postgres', admin_pw, 'postgres') as admin, connect(OWNER, owner_pw, SOURCE) as source:
        baseline = snapshot(source)
        from backend.database.models import Base
        expected_tables=set(Base.metadata.tables)|{'alembic_version'}
        check(set(baseline[0]) == expected_tables, 'Source has expected '+str(len(expected_tables))+' tables')
        with tempfile.TemporaryDirectory(prefix='chmod777_backup_') as tmp:
            dump = Path(tmp) / 'dev.dump'
            try:
                cli('pg_dump', owner_pw, '-F', 'c', '-f', dump, '-d', SOURCE)
                check(dump.stat().st_size > 0, 'Custom-format database backup created')
                admin.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(sql.Identifier(target), sql.Identifier(OWNER)))
                created = True
                admin.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC').format(sql.Identifier(target)))
                # pg_dump without --create does not include database-level ACLs.
                # Reapply the documented database CONNECT grants during restore.
                admin.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO chmod777_app, chmod777_worker, chmod777_billing_consumer').format(sql.Identifier(target)))
                print('Temporary restore database:', target, flush=True)
                cli('pg_restore', owner_pw, '--exit-on-error', '--single-transaction', '--no-owner', '-d', target, dump)
                with connect(OWNER, owner_pw, target) as restored:
                    actual = snapshot(restored)
                    check(actual[0] == baseline[0], 'All table row counts match')
                    compare_rows(baseline[4], actual[4], 'column definitions and nullability')
                    compare_constraints(baseline[1], actual[1])
                    probe_restored_checks(restored)
                    compare_rows(baseline[2], actual[2], 'indexes')
                    check(actual[3] == baseline[3], 'Alembic revision matches')
                    privileges = restored.execute("""SELECT
                        has_schema_privilege('chmod777_app','public','CREATE'),
                        has_table_privilege('chmod777_app','public.audit_logs','DELETE'),
                        has_table_privilege('chmod777_worker','public.users','DELETE'),
                        has_table_privilege('chmod777_app','public.users','SELECT'),
                        has_table_privilege('chmod777_worker','public.jobs','SELECT'),
                        has_column_privilege('chmod777_worker','public.users','password_hash','SELECT'),
                        has_column_privilege('chmod777_worker','public.users','mfa_encrypted','SELECT')""").fetchone()
                    check(privileges == (False, False, False, True, True, False, False), 'Restored table/schema ACL checks match expected restrictions')
                    private_acl = """SELECT has_column_privilege('chmod777_worker','users','email_verification_hash','SELECT'),has_column_privilege('chmod777_worker','users','mfa_pending_encrypted','SELECT'),has_table_privilege('chmod777_billing_consumer','billing_delivery','INSERT'),has_table_privilege('chmod777_billing_consumer','usage_events','UPDATE')"""
                    check(restored.execute(private_acl).fetchone()==source.execute(private_acl).fetchone()==(False,False,True,False),'Restored private account and billing ACL checks match')
                    mock_acl = """SELECT has_table_privilege('chmod777_app','public.mock_runtime_state','SELECT'),
                        has_any_column_privilege('chmod777_app','public.mock_runtime_state','INSERT'),
                        has_any_column_privilege('chmod777_app','public.mock_runtime_state','UPDATE'),
                        has_table_privilege('chmod777_app','public.mock_runtime_state','DELETE'),
                        has_table_privilege('chmod777_app','public.mock_runtime_state','TRUNCATE')"""
                    check(restored.execute(mock_acl).fetchone() == source.execute(mock_acl).fetchone() == (True,False,False,False,False), 'Restored app mock runtime read-only privilege matches')
                    closeout_acl = """SELECT has_table_privilege('chmod777_app','usage_events','INSERT'),has_table_privilege('chmod777_app','worker_heartbeats','UPDATE'),has_table_privilege('chmod777_worker','worker_heartbeats','INSERT'),has_table_privilege('chmod777_app','password_reset_tokens','DELETE'),has_table_privilege('chmod777_app','rate_buckets','DELETE'),has_table_privilege('chmod777_app','mock_debits','DELETE')"""
                    check(restored.execute(closeout_acl).fetchone()==source.execute(closeout_acl).fetchone()==(False,False,True,True,True,False),'Restored worker health and ephemeral retention ACL checks match')
                    db_acl_query = """SELECT has_database_privilege('chmod777_app',current_database(),'CONNECT'),
                        has_database_privilege('chmod777_worker',current_database(),'CONNECT'),
                        has_database_privilege('chmod777_app',current_database(),'CREATE'),
                        has_database_privilege('chmod777_worker',current_database(),'CREATE')"""
                    check(restored.execute(db_acl_query).fetchone() == source.execute(db_acl_query).fetchone() == (True, True, False, False),
                          'Database-level CONNECT and CREATE restrictions match')
                check(snapshot(source) == baseline, 'Source row counts and schema unchanged during drill')
            finally:
                if created:
                    # Never drop SOURCE, and only drop the unique database this run created.
                    admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(target)))
                    print('Temporary restore database removed.', flush=True)
    print('POSTGRESQL BACKUP AND RESTORE TEST PASSED (synthetic data; temporary dump removed)')


if __name__ == '__main__':
    main()
