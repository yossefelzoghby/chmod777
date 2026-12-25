"""Irreversible account-profile anonymization; no infrastructure or ledger deletion."""
import secrets
from sqlalchemy import update, select, delete
from backend.database.models import AuthSession, PasswordReset, RemoteSession, Resource
from backend.security.crypto import digest
from backend.services.remote import close
from backend.services.control import capacity_lock, pending

RETENTION_SECONDS=30*86400

def anonymize_account(s,user,t):
    if user.role!='user' or user.status!='deleted' or user.deleted_at is None or user.deleted_at+RETENTION_SECONDS>t:
        raise ValueError('retention requirements not met')
    if user.anonymized_at is not None:return
    # A reserved invalid login name cannot collide with normal registrations.
    user.username='~deleted-'+user.id
    user.email=None; user.email_verified_at=None
    user.email_verification_hash=None;user.email_verification_expires_at=None
    user.mfa_pending_encrypted=None;user.mfa_pending_session_id=None;user.mfa_pending_expires_at=None
    user.mfa_encrypted=None;user.mfa_last_step=-1
    # Invalid Argon2 encoding; no password, no credential recovery.
    user.password_hash='!anonymized'
    user.last_login=None;user.anonymized_at=t
    # Preserve immutable IDs and session timing; invalidate credential artifacts.
    for auth in s.scalars(select(AuthSession).where(AuthSession.user_id==user.id).with_for_update()):
        if auth.ended_at is None:auth.ended_at=t
        auth.token_hash=digest(secrets.token_urlsafe(32));auth.csrf_hash=digest(secrets.token_urlsafe(32))
    for remote in s.scalars(select(RemoteSession).where(RemoteSession.owner_id==user.id).with_for_update()):
        close(remote,'account_anonymized',t)
        remote.ticket_hash=digest(secrets.token_urlsafe(32))
    s.execute(delete(PasswordReset).where(PasswordReset.user_id==user.id))
    # Clear encrypted guest environment/public-key material only on already deleted mock resources.
    # Existing resource metadata, files, allocated resources and audit/ledger records are retained.
    capacity_lock(s)
    for r in s.scalars(select(Resource).where(Resource.owner_id==user.id,Resource.state=='deleted').with_for_update()):
        if pending(s,r.id):continue
        config=dict(r.config)
        for key in ('environment','environment_encrypted','ssh_public_key'):config.pop(key,None)
        r.config=config
