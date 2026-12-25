"""Manual PostgreSQL integration smoke test for chmod777_dev only.
Run from repository root: python -m backend.tests.postgres_smoke
Uses synthetic accounts; leaves audit/job/event history for evidence.
Never run against production or concurrently with another worker.
"""
from getpass import getpass
from secrets import token_hex, token_urlsafe
from sys import exit
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from backend.main import create_app, Settings, CSRF_COOKIE
from backend.jobs.worker import run_one

ORIGIN = 'https://localhost:8443'
PREFIX = '/api/v1'


def database_url(role):
    return URL.create('postgresql+psycopg', username=role,
                      password=getpass(f'Password for {role}: '),
                      host='127.0.0.1', port=5432, database='chmod777_dev')


def expect(response, status, label):
    if response.status_code != status:
        try:
            code = response.json().get('error', {}).get('code', 'unknown')
        except ValueError:
            code = 'non_json'
        raise RuntimeError(f'{label}: expected HTTP {status}, got {response.status_code} ({code})')
    print(f'PASS: {label} (HTTP {status})', flush=True)
    return response.json().get('data')


def run():
    app_url = database_url('chmod777_app')
    worker_url = database_url('chmod777_worker')
    app = create_app(Settings(app_url.render_as_string(hide_password=False), ORIGIN,
                              Fernet.generate_key().decode(), 'development'))
    worker = create_engine(worker_url, pool_pre_ping=True, hide_parameters=True)
    factory = sessionmaker(worker, expire_on_commit=False)
    try:
        for engine, role in [(app.state.engine, 'chmod777_app'), (worker, 'chmod777_worker')]:
            with engine.connect() as conn:
                actual = conn.execute(text('SELECT current_user, current_database()')).one()
                if tuple(actual) != (role, 'chmod777_dev'):
                    raise RuntimeError('Unexpected database identity')
            print(f'PASS: PostgreSQL connection as {role}', flush=True)
        with worker.connect() as conn:
            if conn.execute(text("SELECT count(*) FROM jobs WHERE state IN ('pending','running')")).scalar_one():
                raise RuntimeError('Existing unfinished jobs: use an idle development database')
        tag = token_hex(5)
        password = 'Synthetic-' + token_urlsafe(24)
        with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as a, \
             TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as b:
            for c, name in [(a, 'pg_a_'+tag), (b, 'pg_b_'+tag)]:
                body = {'username': name, 'password': password}
                expect(c.post(PREFIX+'/auth/register', json=body), 201, f'Register {name}')
                expect(c.post(PREFIX+'/auth/login', json=body), 200, f'Login {name}')
                expect(c.get(PREFIX+'/auth/me'), 200, 'Authenticated profile')
            def headers(c, suffix):
                return {'X-CSRF-Token': c.cookies.get(CSRF_COOKIE), 'Idempotency-Key': tag+'-'+suffix}
            vm = {'name':'pg-smoke','os':'ubuntu-24.04','vcpu':1,'ram_mib':1024,'disk_gib':10,'hostname':'pg-smoke'}
            job = expect(a.post(PREFIX+'/vms', json=vm, headers=headers(a,'create')), 202, 'VM create queued')
            rid, jid = job['resource_id'], job['job_id']
            same = expect(a.post(PREFIX+'/vms', json=vm, headers=headers(a,'create')), 202, 'Idempotent retry')
            if same['job_id'] != jid:
                raise RuntimeError('Duplicate job created')
            expect(b.get(PREFIX+'/vms/'+rid), 404, 'Cross-tenant VM denied')
            expect(b.get(PREFIX+'/jobs/'+jid), 404, 'Cross-tenant job denied')
            expect(b.get(PREFIX+'/admin/users'), 403, 'Normal user admin access denied')
            if not run_one(factory, app.state.providers):
                raise RuntimeError('Worker found no queued job')
            done = expect(a.get(PREFIX+'/jobs/'+jid), 200, 'Read worker result')
            if done['state'] != 'succeeded':
                raise RuntimeError('Worker failed: '+str(done.get('error')))
            print('PASS: Separate worker role completed mock provisioning', flush=True)
            for op, state in [('start','running'), ('shutdown','stopped'), ('delete','deleted')]:
                method = 'DELETE' if op == 'delete' else 'POST'
                path = PREFIX+'/vms/'+rid + ('' if op == 'delete' else '/'+op)
                j = expect(a.request(method, path, headers=headers(a,op)), 202, op+' queued')
                if not run_one(factory, app.state.providers):
                    raise RuntimeError('Worker found no queued job')
                done = expect(a.get(PREFIX+'/jobs/'+j['job_id']), 200, op+' job result')
                if done['state'] != 'succeeded':
                    raise RuntimeError(op+' failed: '+str(done.get('error')))
                r = expect(a.get(PREFIX+'/vms/'+rid), 404 if op=='delete' else 200, op+' resource state')
                if op != 'delete' and r['state'] != state:
                    raise RuntimeError('Unexpected resource state')
            expect(a.post(PREFIX+'/auth/logout'), 403, 'CSRF protection')
            for c in [a,b]:
                expect(c.post(PREFIX+'/auth/logout', headers=headers(c,'logout')), 200, 'Logout')
                expect(c.get(PREFIX+'/auth/me'), 401, 'Revoked session denied')
        print('POSTGRESQL SMOKE TEST PASSED (mock compute; no real VM created)', flush=True)
    finally:
        worker.dispose()
        app.state.engine.dispose()


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        # Avoid echoing SQL parameters, passwords, URLs, or tokens.
        orig = getattr(exc, 'orig', None)
        if orig is not None:
            print('FAIL:', type(exc).__name__, 'SQLSTATE:', getattr(orig,'sqlstate',None),
                  'Database message:', getattr(getattr(orig,'diag',None),'message_primary','unavailable'))
        elif type(exc) is RuntimeError:
            print('FAIL:', str(exc))
        else:
            print('FAIL:', type(exc).__name__, '- inspect locally; do not share secrets')
        exit(1)
