"""Offline break-glass MFA recovery; never import into HTTP routes.
Requires trusted deployment operator, migration credentials, identity verification
outside the application, and proof of possession of the newly enrolled factor.
"""
import base64
import getpass
import hmac
import os
import secrets
from uuid import uuid4
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session
from backend.database.models import User, AuthSession, PasswordReset, AuditLog, now
from backend.security.crypto import PH, totp
from backend.services.control import revoke_remote


def recover(s, username, password, secret, code, key, reason, epoch):
    if not 12 <= len(password) <= 128 or not 3 <= len(reason.strip()) <= 400:
        raise ValueError('Invalid recovery inputs')
    if not hmac.compare_digest(totp(secret, epoch // 30), code):
        raise ValueError('New authenticator proof failed')
    u = s.scalar(select(User).where(User.username == username, User.role == 'admin', User.status == 'active').with_for_update())
    if u is None:
        raise ValueError('Active admin required')
    u.password_hash = PH.hash(password)
    u.mfa_encrypted = Fernet(key.encode()).encrypt(secret.encode()).decode()
    u.mfa_last_step = epoch // 30
    u.mfa_pending_encrypted=None;u.mfa_pending_session_id=None;u.mfa_pending_expires_at=None
    s.execute(update(AuthSession).where(AuthSession.user_id == u.id, AuthSession.ended_at.is_(None)).values(ended_at=epoch))
    s.execute(update(PasswordReset).where(PasswordReset.user_id == u.id, PasswordReset.used_at.is_(None)).values(used_at=epoch))
    revoke_remote(s, u.id)
    # Actor FK refers to the recovered account, not an assertion of its prior authentication.
    # The reason explicitly identifies the offline operator mechanism.
    s.add(AuditLog(actor_id=u.id, target_id=u.id, action='offline_mfa_recovery', reason='Offline deployment operator; '+reason.strip(), request_id=str(uuid4()), result='succeeded'))


def main():
    url = os.environ['DATABASE_URL']
    if not url.startswith('postgresql+psycopg://'):
        raise SystemExit('PostgreSQL required')
    if input('After verifying admin identity out of band, type RECOVER: ') != 'RECOVER':
        raise SystemExit('Cancelled')
    username = input('Active admin username: ').strip().lower()
    reason = input('Recovery incident/reference (no secrets): ').strip()
    password = getpass.getpass('New password (12+ characters): ')
    if password != getpass.getpass('Confirm password: '):
        raise SystemExit('Passwords do not match')
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    key = os.environ['MFA_ENCRYPTION_KEY']
    Fernet(key.encode())
    print('Enroll this new secret privately, using six digits / SHA1 / 30 seconds:', secret)
    code = getpass.getpass('Current code from new authenticator: ')
    engine = create_engine(url, hide_parameters=True)
    try:
        with Session(engine) as s, s.begin():
            recover(s, username, password, secret, code, key, reason, now())
    finally:
        engine.dispose()
    print('Recovery complete. Old sessions revoked. Wait for next TOTP interval before login. Clear private terminal scrollback.')

if __name__ == '__main__':
    main()
