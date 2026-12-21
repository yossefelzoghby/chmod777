"""Independent, bounded maintenance of synthetic authentication/session artifacts.
Does not read credentials, run compute, or mutate billing/audit history.
"""
import logging
import os
import time
from sqlalchemy import select, update, delete, or_, and_, text
from sqlalchemy.exc import SQLAlchemyError
from backend.database.models import User, AuthSession, RemoteSession, PasswordReset, RateBucket, now
from backend.services.remote import close, IDLE_SECONDS

TOKEN_RETENTION_SECONDS=86400
BATCH_SIZE=250
log=logging.getLogger(__name__)

def tick(factory,epoch=None,idle_seconds=900,absolute_seconds=28800):
    t=now() if epoch is None else epoch
    counts=dict(auth=0,remote=0,reset=0,verification=0,mfa=0,rate=0)
    expiration=or_(AuthSession.last_activity<=t-idle_seconds,AuthSession.started_at<=t-absolute_seconds)
    abandoned=or_(and_(RemoteSession.consumed_at.is_(None),RemoteSession.expires_at<=t),
                  and_(RemoteSession.consumed_at.is_not(None),RemoteSession.last_activity<=t-IDLE_SECONDS),
                  RemoteSession.auth_session_id.in_(select(AuthSession.id).where(AuthSession.ended_at.is_not(None))),RemoteSession.revoked_at.is_not(None))
    # Discover candidate owners without locking other users. Each transaction uses the API/worker owner-first lock ordering.
    with factory() as s:
        ids=set(s.scalars(select(AuthSession.user_id).where(AuthSession.ended_at.is_(None),expiration).distinct().order_by(AuthSession.user_id).limit(BATCH_SIZE)))
        ids.update(s.scalars(select(RemoteSession.owner_id).where(RemoteSession.ended_at.is_(None),abandoned).distinct().order_by(RemoteSession.owner_id).limit(BATCH_SIZE)))
        ids.update(s.scalars(select(User.id).where(or_(User.email_verification_expires_at<=t-TOKEN_RETENTION_SECONDS,User.mfa_pending_expires_at<=t)).order_by(User.id).limit(BATCH_SIZE)))
    for owner in sorted(ids):
        with factory.begin() as s:
            if not s.scalar(select(User.id).where(User.id==owner).with_for_update()):continue
            sessions=list(s.scalars(select(AuthSession).where(AuthSession.user_id==owner,AuthSession.ended_at.is_(None),expiration).with_for_update()))
            for auth in sessions:
                auth.ended_at=min(auth.last_activity+idle_seconds,auth.started_at+absolute_seconds)
                counts['auth']+=1
            s.flush()
            q=select(RemoteSession,AuthSession.ended_at,AuthSession.last_activity,AuthSession.started_at).join(AuthSession,AuthSession.id==RemoteSession.auth_session_id).where(RemoteSession.owner_id==owner,RemoteSession.ended_at.is_(None),abandoned).with_for_update(of=RemoteSession)
            for row,auth_end,auth_last,auth_start in s.execute(q):
                cutoffs=[]
                if auth_end is not None:
                    reason='auth_session_expired' if auth_end>=min(auth_last+idle_seconds,auth_start+absolute_seconds) else 'auth_session_revoked'
                    cutoffs.append((auth_end,reason))
                if row.consumed_at is None and row.expires_at<=t: cutoffs.append((row.expires_at,'ticket_expired'))
                if row.last_activity is not None and row.last_activity<=t-IDLE_SECONDS: cutoffs.append((row.last_activity+IDLE_SECONDS,'idle_timeout'))
                if row.revoked_at is not None: cutoffs.append((row.revoked_at,row.disconnect_reason or 'authorization_revoked'))
                if not cutoffs: continue
                end,reason=min(cutoffs)
                # Historical inconsistent records are never assigned a negative duration.
                close(row,reason,max(end,row.started_at or end))
                counts['remote']+=1
            counts['verification']+=s.execute(update(User).where(User.id==owner,User.email_verification_expires_at<=t-TOKEN_RETENTION_SECONDS).values(email_verification_hash=None,email_verification_expires_at=None)).rowcount
            counts['mfa']+=s.execute(update(User).where(User.id==owner,User.mfa_pending_expires_at<=t).values(mfa_pending_encrypted=None,mfa_pending_session_id=None,mfa_pending_expires_at=None)).rowcount
    with factory.begin() as s:
        expired=select(PasswordReset.id).where(PasswordReset.expires_at<=t-TOKEN_RETENTION_SECONDS).order_by(PasswordReset.expires_at,PasswordReset.id).limit(BATCH_SIZE)
        counts['reset']=s.execute(delete(PasswordReset).where(PasswordReset.id.in_(expired),PasswordReset.expires_at<=t-TOKEN_RETENTION_SECONDS)).rowcount
        # Current windows are never removed; this is only retention of already-expired windows.
        counts['rate']=s.execute(delete(RateBucket).where(RateBucket.window<t//60-1440)).rowcount
    return counts

def main():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    url=os.environ['DATABASE_URL']
    if os.getenv('APP_MODE','development')!='development' or not url.startswith('postgresql'):
        raise RuntimeError('Only local PostgreSQL development maintenance is enabled')
    engine=create_engine(url,hide_parameters=True,pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            if conn.execute(text('SELECT current_user')).scalar_one()!='chmod777_app':
                raise RuntimeError('Maintenance requires chmod777_app database identity')
        factory=sessionmaker(engine,expire_on_commit=False)
        while True:
            try:
                tick(factory)
            except SQLAlchemyError:
                log.warning('Maintenance database operation failed; retrying')
            time.sleep(30)
    finally:engine.dispose()

if __name__=='__main__':main()
