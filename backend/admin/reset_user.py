"""Offline password reset delivery for verified synthetic/dev users.
A trusted operator must privately hand the one-time token to the verified user.
No email service or identity-proofing workflow is provided.
"""
import getpass
import os
import secrets
from uuid import uuid4
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session
from backend.database.models import User, AuthSession, PasswordReset, AuditLog, now
from backend.security.crypto import digest, verify_password, verify_totp
from backend.services.control import revoke_remote


def issue(s, admin_name, password, otp, target_name, reason, key, epoch):
    if not 3<=len(reason.strip())<=400 or admin_name==target_name:
        raise ValueError('Invalid reset request')
    actor=s.scalar(select(User).where(User.username==admin_name,User.role=='admin',User.status=='active').with_for_update())
    if not actor or not verify_password(actor.password_hash,password) or not verify_totp(actor,otp,key,epoch):
        raise ValueError('Invalid credentials')
    target=s.scalar(select(User).where(User.username==target_name,User.role=='user',User.status=='active').with_for_update())
    if not target: raise ValueError('Active ordinary user required')
    s.execute(update(PasswordReset).where(PasswordReset.user_id==target.id,PasswordReset.used_at.is_(None)).values(used_at=epoch))
    s.execute(update(AuthSession).where(AuthSession.user_id==target.id,AuthSession.ended_at.is_(None)).values(ended_at=epoch))
    revoke_remote(s,target.id)
    token=secrets.token_urlsafe(32)
    s.add(PasswordReset(user_id=target.id,token_hash=digest(token),expires_at=epoch+900))
    s.add(AuditLog(actor_id=actor.id,target_id=target.id,action='offline_user_reset',reason=reason.strip(),request_id=str(uuid4()),result='succeeded'))
    return token


def main():
    url=os.environ['DATABASE_URL']
    if not url.startswith('postgresql+psycopg://'): raise SystemExit('PostgreSQL required')
    if input('Verify target identity and private delivery channel first. Type ISSUE: ')!='ISSUE': raise SystemExit('Cancelled')
    admin=input('Active admin username: ').strip().lower()
    target=input('Verified ordinary username: ').strip().lower()
    reason=input('Reset reference (no secrets): ').strip()
    password=getpass.getpass('Admin password: ')
    otp=getpass.getpass('Fresh admin TOTP: ')
    engine=create_engine(url,hide_parameters=True)
    try:
        with Session(engine) as s,s.begin():
            token=issue(s,admin,password,otp,target,reason,os.environ['MFA_ENCRYPTION_KEY'],now())
    finally:
        engine.dispose()
    print('Deliver privately to verified user only. Expires in 15 minutes; one use:',token)
    print('Never paste in logs or chat. Clear private terminal scrollback.')

if __name__=='__main__': main()
