"""Offline deployment bootstrap; never expose through public HTTP."""
import base64, getpass, os, re, secrets
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from backend.database.models import User, Quota, MockWallet
from backend.security.crypto import PH


def main():
    url=os.environ['DATABASE_URL']
    if not url.startswith('postgresql'):
        raise SystemExit('PostgreSQL required')
    username=input('First admin username: ').strip().lower()
    if not re.fullmatch(r'[a-z0-9_.-]{3,64}',username): raise SystemExit('Invalid username')
    password=getpass.getpass('Password (12+ characters): ')
    if not 12<=len(password)<=128 or password!=getpass.getpass('Confirm password: '): raise SystemExit('Invalid password or mismatch')
    secret=base64.b32encode(secrets.token_bytes(20)).decode()
    encrypted=Fernet(os.environ['MFA_ENCRYPTION_KEY'].encode()).encrypt(secret.encode()).decode()
    with Session(create_engine(url)) as s, s.begin():
        s.execute(text('SELECT pg_advisory_xact_lock(770005)'))
        if s.scalar(select(User.id).where(User.role=='admin').limit(1)): raise SystemExit('An admin already exists')
        u=User(username=username,password_hash=PH.hash(password),role='admin',status='active',mfa_encrypted=encrypted)
        s.add(u); s.flush(); s.add(Quota(user_id=u.id)); s.add(MockWallet(owner_id=u.id))
    print('Enroll this TOTP secret in an authenticator (private terminal only):', secret)
    print('Do not record or share this secret; clear terminal scrollback.')

if __name__=='__main__': main()
