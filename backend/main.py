import asyncio
"""Independent mock control-plane implementation."""
from dataclasses import dataclass
from datetime import datetime, timezone
import base64, hmac, os, secrets
from uuid import UUID, uuid4
from fastapi import FastAPI, Depends, HTTPException, Request, Response, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, StrictBool, EmailStr
from sqlalchemy import create_engine, select, update, func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from backend.database.models import Base, User, AuthSession, Quota, AuditLog, RateBucket, Resource, RemoteSession, PasswordReset, SecurityEvent, MockWallet, Notification, now
from backend.services.providers import mock_providers, MockCompute
from backend.security.container_secrets import checked_key
from backend.services.control import deactivate_work, revoke_remote, usage, QUOTA_FIELDS, enqueue, pending, fingerprint
from backend.schemas.resources import ProfilePatch, QuotaPatch, ResetRequest, ResetConfirm, EmailConfirm, MFAEnrollStart, MFAEnrollConfirm
from backend.security.crypto import PH, digest, verify_password, verify_totp, totp
from backend.security.body_limit import BodyLimit
from backend.schemas.final_responses import AccountResponse


@dataclass(frozen=True)
class Settings:
    database_url: str
    origin: str
    mfa_key: str
    mode: str = 'development'
    idle_seconds: int = 900
    absolute_seconds: int = 28800
    container_secret_key: str | None = None

    @classmethod
    def from_env(cls):
        return cls(os.environ['DATABASE_URL'], os.environ['APP_ORIGIN'], os.environ['MFA_ENCRYPTION_KEY'], os.getenv('APP_MODE', 'development'), container_secret_key=os.getenv('CONTAINER_SECRET_KEY'))


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Credentials(StrictModel):
    username: str = Field(min_length=3, max_length=64, pattern=r'^[a-zA-Z0-9_.-]+$')
    password: str = Field(min_length=12, max_length=128)


class Registration(Credentials):
    email: EmailStr | None = Field(default=None,max_length=254)


class AdminCreate(Registration):
    admin_password: str = Field(min_length=12,max_length=128)
    otp: str = Field(pattern=r'^\d{6}$')
    reason: str = Field(min_length=3,max_length=500)


class Login(Credentials):
    otp: str | None = Field(default=None, pattern=r'^\d{6}$')


class AdminAction(StrictModel):
    reason: str = Field(min_length=3, max_length=500)
    password: str = Field(min_length=12, max_length=128)
    otp: str = Field(pattern=r'^\d{6}$')
    confirm: StrictBool = False


class ChangePassword(StrictModel):
    old_password: str = Field(min_length=12, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)
    otp: str | None = Field(default=None, pattern=r'^\d{6}$')


PERMISSIONS = {'user': set(), 'admin': {'user.read', 'user.manage', 'security.read','resource.manage_all','billing.adjust'}}
COOKIE = '__Host-chmod777_session'
CSRF_COOKIE = '__Host-chmod777_csrf'


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts is not None else None


def public_user(u):
    return {'id': u.id, 'username': u.username, 'role': u.role, 'status': u.status, 'created_at': utc(u.created_at), 'last_login': utc(u.last_login), 'email':u.email, 'email_verified':u.email_verified_at is not None, 'mfa_enrolled':u.mfa_encrypted is not None}


def fail(status, code):
    raise HTTPException(status, detail=code)


def create_app(settings: Settings, providers=None, reset_delivery=None):
    from cryptography.fernet import Fernet
    Fernet(settings.mfa_key.encode())
    if settings.mode not in {'development', 'test'}:
        raise RuntimeError('Mock control plane is not production ready; production startup is disabled.')
    if not settings.origin.startswith('https://'):
        raise RuntimeError('HTTPS origin required')
    sqlite = settings.database_url.startswith('sqlite')
    if sqlite and settings.mode != 'test':
        raise RuntimeError('SQLite is only allowed for isolated unit tests')
    if not sqlite and not settings.database_url.startswith('postgresql'):
        raise RuntimeError('PostgreSQL required')
    engine = create_engine(settings.database_url, hide_parameters=True, **({'connect_args': {'check_same_thread': False}, 'poolclass': StaticPool} if sqlite else {
        'pool_pre_ping': True,
        'pool_timeout': 15,
        'connect_args': {
            'options': '-c lock_timeout=5000 -c statement_timeout=30000'
        }
    }))
    if sqlite:
        from sqlalchemy import event
        @event.listens_for(engine, 'connect')
        def enable_fks(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
    factory = sessionmaker(engine, expire_on_commit=False)
    app = FastAPI(title='chmod777 control plane — mock integration', version='0.4.0')
    from backend.api.openapi_contract import ContractRoute
    app.router.route_class=ContractRoute
    app.state.engine = engine
    app.state.sessions = factory
    app.state.providers = providers or mock_providers()
    # No real host adapter can be installed in the public API process during this phase.
    if type(app.state.providers.virtualization) is not MockCompute or type(app.state.providers.podman) is not MockCompute:
        raise RuntimeError('Real compute adapters are worker-only; API startup refused')
    key=settings.container_secret_key or (Fernet.generate_key().decode() if settings.mode=='test' else os.getenv('CONTAINER_SECRET_KEY'))
    app.state.container_secret_key=checked_key(key)
    if hmac.compare_digest(app.state.container_secret_key,settings.mfa_key):
        raise RuntimeError('Use separate MFA and container encryption keys')
    # Test-only delivery sink; development requires a real delivery adapter.
    from backend.services.reset_delivery import MockResetDelivery, LocalSMTPDelivery
    app.state.reset_delivery = reset_delivery if reset_delivery is not None else (MockResetDelivery() if settings.mode == 'test' else LocalSMTPDelivery.from_env())
    app.add_middleware(CORSMiddleware, allow_origins=[settings.origin], allow_credentials=True, allow_methods=['GET','POST','PATCH','DELETE'], allow_headers=['Content-Type','X-CSRF-Token','Idempotency-Key'])

    @app.middleware('http')
    async def security_headers(request, call_next):
        request.state.request_id = str(uuid4())
        if request.method not in {'GET','HEAD','OPTIONS'} and request.headers.get('origin') != settings.origin:
            response = JSONResponse(status_code=403, content={'error': {'code': 'invalid_origin', 'message': 'Request rejected'}, 'request_id': request.state.request_id})
        else:
            response = await call_next(request)
        def persist_security_events():
            failed_admin = getattr(request.state, 'admin_attempt', None) if response.status_code >= 400 else None
            failed_privileged_request=(response.status_code>=400 and request.url.path.startswith('/api/v1/admin/') and request.method not in {'GET','HEAD','OPTIONS'})
            if response.status_code in {401,403,429} or failed_admin or failed_privileged_request or (response.status_code==404 and getattr(request.state,'authenticated',False)):
                with factory.begin() as audit_db:
                    audit_db.add(SecurityEvent(request_id=request.state.request_id,code=f'http_{response.status_code}',actor_id=getattr(request.state,'actor_id',None)))
                    # Persist known-target failed admin actions after the request transaction rolls back.
                    if failed_admin:
                        actor, target, action, reason = failed_admin
                        if audit_db.get(User, actor) and audit_db.get(User, target):
                            audit_db.add(AuditLog(actor_id=actor,target_id=target,action=action,reason=reason,request_id=request.state.request_id,result='failed'))
            if getattr(request.state,'billing_denial',False) and getattr(request.state,'authenticated',False):
                with factory.begin() as billing_db:
                    billing_db.add(Notification(owner_id=request.state.actor_id,code='insufficient_balance'))
        await asyncio.to_thread(persist_security_events)
        response.headers['X-Request-ID'] = request.state.request_id
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        if exc.detail=='insufficient_balance': request.state.billing_denial=True
        return JSONResponse(status_code=exc.status_code, content={'error': {'code': exc.detail if isinstance(exc.detail,str) else 'request_failed', 'message': 'Request rejected'}, 'request_id': request.state.request_id})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse(status_code=422, content={'error': {'code': 'invalid_input', 'message': 'Invalid request fields'}, 'request_id': request.state.request_id})

    def out(request, data):
        return {'data': data, 'request_id': request.state.request_id}

    def db():
        with factory() as s:
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise

    def throttle(request, name, limit=10):
        # Durable fixed window. Proxy forwarding headers are deliberately not trusted.
        # Deploy proxy-aware trusted IP extraction before multi-client integration.
        key = digest(name + ':' + (request.client.host if request.client else 'unknown'))
        window = now() // 60
        with factory.begin() as s:
            if sqlite:
                from sqlalchemy.dialects.sqlite import insert
            else:
                from sqlalchemy.dialects.postgresql import insert
            q = insert(RateBucket).values(key=key, window=window, attempts=1)
            q = q.on_conflict_do_update(index_elements=['key','window'], set_={'attempts': RateBucket.attempts+1}).returning(RateBucket.attempts)
            attempts = s.execute(q).scalar_one()
        if attempts > limit:
            fail(429,'rate_limited')

    def sensitive_limit(request: Request):
        throttle(request, 'sensitive', 10)

    def clear_pending_mfa(u):
        u.mfa_pending_encrypted=None
        u.mfa_pending_session_id=None
        u.mfa_pending_expires_at=None

    def revoke(s, user_id):
        u=s.get(User,user_id)
        if u: clear_pending_mfa(u)
        s.execute(update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.ended_at.is_(None)).values(ended_at=now()))
        revoke_remote(s,user_id)

    def invalidate_resets(s, user_id):
        s.execute(update(PasswordReset).where(PasswordReset.user_id==user_id,PasswordReset.used_at.is_(None)).values(used_at=now()))

    def session_seconds(s, user_id):
        t=now()
        return sum(max(0,min(a.ended_at if a.ended_at is not None else t,a.last_activity+settings.idle_seconds,a.started_at+settings.absolute_seconds)-a.started_at)
                   for a in s.scalars(select(AuthSession).where(AuthSession.user_id==user_id)))

    def record_admin_attempt(request, actor, target, action, reason):
        try: target=str(UUID(target))
        except (ValueError, TypeError): return
        request.state.admin_attempt=(actor.id,target,action,reason)

    def current(request: Request, s: Session = Depends(db, scope="function")):
        token = request.cookies.get(COOKIE)
        if not token:
            fail(401,'not_authenticated')
        # Lock user first, then session: same order as account revocation.
        token_hash = digest(token)
        user_id = s.scalar(select(AuthSession.user_id).where(AuthSession.token_hash == token_hash))
        if user_id is None:
            fail(401, 'not_authenticated')

        # Do not hold authentication locks during slow dashboard polling.
        path = request.url.path
        polling = not sqlite and (
            (request.method == "GET"
             and path.startswith("/api/v1/portal/")
             and not path.startswith("/api/v1/portal/admin/"))
            or (request.method == "POST"
                and path == "/api/v1/account/heartbeat")
        )

        if polling:
            u = s.scalar(
                select(User).where(User.id == user_id)
                .with_for_update(skip_locked=True)
            ) if user_id else None

            sess = s.scalar(
                select(AuthSession)
                .where(AuthSession.token_hash == token_hash)
                .with_for_update(skip_locked=True)
            ) if u else None

            activity_locked = u is not None and sess is not None

            if not activity_locked:
                # Never authenticate using unlocked fallback data.
                # Release any partial lock and ask the client to retry.
                s.rollback()
                fail(503, 'authentication_temporarily_unavailable')
        else:
            u = s.scalar(select(User).where(User.id == user_id).with_for_update()) if user_id else None
            sess = s.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash).with_for_update()) if u else None
        t = now()
        if not u or u.status != 'active' or not sess or sess.ended_at is not None or t - sess.last_activity >= settings.idle_seconds or t - sess.started_at >= settings.absolute_seconds:
            fail(401,'not_authenticated')
        request.state.actor_id=u.id
        if request.method not in {'GET','HEAD','OPTIONS'}:
            csrf = request.headers.get('X-CSRF-Token','')
            if not csrf or not hmac.compare_digest(digest(csrf), sess.csrf_hash):
                fail(403,'csrf_failed')
        request.state.authenticated=True
        request.state.actor_id=u.id
        if not polling or activity_locked:
            sess.last_activity = max(sess.last_activity, t)

        if polling:
            s.commit()

        return u, sess

    def permission(p):
        def check(identity=Depends(current)):
            if p not in PERMISSIONS.get(identity[0].role, set()):
                fail(403,'forbidden')
            return identity
        return check

    def clear_cookies(response):
        for name in (COOKIE, CSRF_COOKIE):
            response.delete_cookie(name, path='/', secure=True, httponly=(name==COOKIE), samesite='strict')

    @app.post('/api/v1/auth/register', status_code=201,response_model=AccountResponse)
    def register(body: Registration, request: Request, s: Session = Depends(db, scope="function")):
        throttle(request,'register',5)
        u = User(username=body.username.lower(),email=body.email.lower() if body.email else None,password_hash=PH.hash(body.password),role='user',status='active')
        s.add(u)
        try:
            s.flush()
            s.add(Quota(user_id=u.id));s.add(MockWallet(owner_id=u.id))
            s.flush()
        except IntegrityError:
            fail(409,'registration_unavailable')
        return out(request,public_user(u))

    @app.post('/api/v1/auth/login',response_model=AccountResponse)
    def login(body: Login, request: Request, response: Response, s: Session = Depends(db, scope="function")):
        throttle(request,'login',10)
        u = s.scalar(select(User).where(User.username == body.username.lower()).with_for_update())
        valid = verify_password(u.password_hash if u else None,body.password)
        if not valid or not u or u.status != 'active':
            fail(401,'invalid_credentials')
        if u.role == 'admin' and not verify_totp(u,body.otp,settings.mfa_key,now()):
            fail(401,'invalid_credentials')
        old = request.cookies.get(COOKIE)
        if old:
            prior_session=s.scalar(select(AuthSession.id).where(AuthSession.token_hash==digest(old),AuthSession.user_id==u.id))
            if prior_session:
                from backend.services.remote import close_matching
                close_matching(s,'session_rotated',auth_session_id=prior_session)
            s.execute(update(AuthSession).where(AuthSession.token_hash == digest(old),AuthSession.user_id == u.id,AuthSession.ended_at.is_(None)).values(ended_at=now()))
        token, csrf = secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        s.add(AuthSession(user_id=u.id,token_hash=digest(token),csrf_hash=digest(csrf)))
        u.last_login = now()
        s.commit()
        response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite='strict', path='/', max_age=settings.absolute_seconds)
        response.set_cookie(CSRF_COOKIE, csrf, secure=True, httponly=False, samesite='strict', path='/', max_age=settings.absolute_seconds)
        return out(request,public_user(u))

    @app.get('/api/v1/auth/me',response_model=AccountResponse)
    def me(request: Request, identity=Depends(current)):
        return out(request,public_user(identity[0]))

    @app.post('/api/v1/auth/logout')
    def logout(request: Request,response: Response,identity=Depends(current),s: Session=Depends(db, scope="function")):
        identity[1].ended_at=now()
        if identity[0].mfa_pending_session_id==identity[1].id: clear_pending_mfa(identity[0])
        from backend.services.remote import close_matching
        close_matching(s,'logout',auth_session_id=identity[1].id)
        s.commit()
        clear_cookies(response)
        return out(request,{'logged_out': True})

    @app.post('/api/v1/account/password', dependencies=[Depends(sensitive_limit)])
    def password(body: ChangePassword,request: Request,response: Response,identity=Depends(current),s: Session=Depends(db, scope="function")):
        u=identity[0]
        if u.role=='admin':record_admin_attempt(request,u,u.id,'admin_password_change','Authenticated password change')
        if not verify_password(u.password_hash,body.old_password) or (u.role=='admin' and not verify_totp(u,body.otp,settings.mfa_key,now())):
            fail(401,'invalid_credentials')
        u.password_hash=PH.hash(body.new_password)
        invalidate_resets(s,u.id)
        revoke(s,u.id)
        if u.role=='admin':s.add(AuditLog(actor_id=u.id,target_id=u.id,action='admin_password_change',reason='Authenticated password change',request_id=request.state.request_id,result='succeeded'))
        s.commit()
        clear_cookies(response)
        return out(request,{'password_changed': True})

    @app.get('/api/v1/admin/users')
    def list_users(request: Request,offset: int=Query(0,ge=0),limit: int=Query(25,ge=1,le=100),status: str|None=Query(None,pattern='^(active|inactive|deleted)$'),search: str=Query('',max_length=64),role: str|None=Query(None,pattern='^(user|admin)$'),identity=Depends(permission('user.read')),s: Session=Depends(db, scope="function")):
        q=select(User)
        if status: q=q.where(User.status==status)
        if role: q=q.where(User.role==role)
        if search: q=q.where(User.username.contains(search.lower(),autoescape=True))
        users=s.scalars(q.order_by(User.username).offset(offset).limit(limit)).all()
        return out(request,[public_user(u) for u in users])

    @app.get('/api/v1/admin/users/{user_id}')
    def get_user(user_id: str,request: Request,identity=Depends(permission('user.read')),s: Session=Depends(db, scope="function")):
        u=s.get(User,user_id)
        if not u: fail(404,'not_found')
        q=s.get(Quota,user_id)
        return out(request,{**public_user(u),'allocated':usage(s,u.id),'quota': {k:getattr(q,k) for k in QUOTA_FIELDS} if q else None,'dashboard_session_seconds':session_seconds(s,u.id),'dashboard_duration_definition':'sum_of_sessions_not_active_work','dashboard_duration_billed':False,'wallet':app.state.providers.billing.view(s,u.id,'wallet') if 'billing.adjust' in PERMISSIONS.get(identity[0].role,set()) else None})

    @app.get('/api/v1/admin/users/{user_id}/resources')
    def user_resources(user_id:UUID,request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(permission('user.read')),s:Session=Depends(db, scope="function")):
        if not s.get(User,str(user_id)): fail(404,'not_found')
        rows=s.scalars(select(Resource).where(Resource.owner_id==str(user_id),Resource.state!='deleted').order_by(Resource.created_at,Resource.id).offset(offset).limit(limit))
        return out(request,[{'id':r.id,'kind':r.kind,'name':r.name,'state':r.state,'created_at':utc(r.created_at)} for r in rows])

    def admin_action(user_id: str,action: str,body: AdminAction,request: Request,identity=Depends(permission('user.manage')),s: Session=Depends(db, scope="function")):
        actor=identity[0]
        if action not in {'activate','deactivate','force-logout','soft-delete'}: fail(404,'not_found')
        record_admin_attempt(request,actor,user_id,action,body.reason)
        if not verify_password(actor.password_hash,body.password) or not verify_totp(actor,body.otp,settings.mfa_key,now()): fail(401,'invalid_credentials')
        if user_id==actor.id: fail(409,'self_management_blocked')
        if not sqlite: s.execute(text('SELECT pg_advisory_xact_lock(770005)'))
        target=s.scalar(select(User).where(User.id==user_id).with_for_update())
        if not target: fail(404,'not_found')
        # Phase 1 protects all admin accounts; admin lifecycle requires further policy work.
        if target.role=='admin': fail(409,'admin_target_protected')
        if target.status=='deleted': fail(409,'deleted_account')
        if action=='soft-delete':
            if not body.confirm or target.status!='inactive': fail(409,'inactive_and_confirmation_required')
            target.status='deleted'
            target.deleted_at=now()
        elif action=='deactivate': target.status='inactive'
        elif action=='activate': target.status='active'
        if action!='activate': revoke(s,target.id)
        if action in {'deactivate','soft-delete'}:
            invalidate_resets(s,target.id)
            deactivate_work(s,target.id)
        s.add(AuditLog(actor_id=actor.id,target_id=target.id,action=action,reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        s.commit()
        return out(request,public_user(target))

    @app.get('/api/v1/admin/audit')
    def audit(request: Request,limit: int=Query(25,ge=1,le=100),offset: int=Query(0,ge=0),identity=Depends(permission('security.read')),s: Session=Depends(db, scope="function")):
        rows=s.scalars(select(AuditLog).order_by(AuditLog.timestamp.desc(),AuditLog.id).offset(offset).limit(limit)).all()
        return out(request,[{'actor_id': a.actor_id,'target_id': a.target_id,'action':a.action,'reason':a.reason,'timestamp':utc(a.timestamp),'request_id':a.request_id,'result':a.result} for a in rows])

    # Explicit route registration avoids a broad catch-all swallowing admin endpoints.
    def action_route(action):
        def endpoint(user_id:str,body:AdminAction,request:Request,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
            return admin_action(user_id,action,body,request,identity,s)
        return endpoint
    for action in ['activate','deactivate','force-logout','soft-delete']:
        app.add_api_route('/api/v1/admin/users/{user_id}/'+action,action_route(action),methods=['POST'],dependencies=[Depends(sensitive_limit)],name='admin_'+action)
    app.add_api_route('/api/v1/admin/users/{user_id}',action_route('soft-delete'),methods=['DELETE'],dependencies=[Depends(sensitive_limit)],name='admin_delete')

    @app.post('/api/v1/admin/users/{user_id}/anonymize',dependencies=[Depends(sensitive_limit)])
    def anonymize(user_id:UUID,body:AdminAction,request:Request,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
        from backend.services.retention import anonymize_account, RETENTION_SECONDS
        actor=identity[0];target_id=str(user_id)
        record_admin_attempt(request,actor,target_id,'account_anonymize',body.reason)
        if not verify_password(actor.password_hash,body.password) or not verify_totp(actor,body.otp,settings.mfa_key,now()):fail(401,'invalid_credentials')
        if not body.confirm or target_id==actor.id:fail(409,'confirmation_required')
        if not sqlite:s.execute(text('SELECT pg_advisory_xact_lock(770005)'))
        target=s.scalar(select(User).where(User.id==target_id).with_for_update())
        if not target:fail(404,'not_found')
        if target.role!='user' or target.status!='deleted':fail(409,'deleted_user_required')
        t=now()
        if target.deleted_at is None or target.deleted_at+RETENTION_SECONDS>t:fail(409,'retention_period_active')
        replay=target.anonymized_at is not None
        if not replay:anonymize_account(s,target,t)
        s.add(AuditLog(actor_id=actor.id,target_id=target_id,action='account_anonymize',reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,{'user_id':target.id,'anonymized_at':utc(target.anonymized_at),'replayed':replay,'history_preserved':True})

    @app.get('/api/v1/admin/health')
    def health(request:Request,identity=Depends(permission('security.read')),s:Session=Depends(db, scope="function")):
        from backend.services.health import status
        return out(request,status(s))

    @app.post('/api/v1/account/heartbeat')
    def heartbeat(request:Request,identity=Depends(current)):
        return out(request,{'last_activity':utc(identity[1].last_activity)})

    @app.get('/api/v1/account/session-duration')
    def duration(request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        # Sum of session intervals, not work time. Cap open sessions at idle/absolute expiry.
        return out(request,{'seconds':session_seconds(s,identity[0].id),'definition':'sum_of_sessions_not_active_work','billed':False})

    @app.patch('/api/v1/account/profile',response_model=AccountResponse)
    def profile(body:ProfilePatch,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        u=identity[0]
        email_changed=body.email is not None and body.email.lower()!=u.email
        if u.role=='admin':record_admin_attempt(request,u,u.id,'admin_profile_change','Authenticated profile change')
        if email_changed or u.role=='admin':
            sensitive_limit(request)
            if not body.password or not verify_password(u.password_hash,body.password) or (u.role=='admin' and not verify_totp(u,body.otp,settings.mfa_key,now())):
                fail(401,'invalid_credentials')
        if email_changed:
            u.email=body.email.lower()
            u.email_verified_at=None
            u.email_verification_hash=None
            u.email_verification_expires_at=None
            invalidate_resets(s,u.id)
        if body.username is not None: u.username=body.username.lower()
        try: s.flush()
        except IntegrityError: fail(409,'profile_unavailable')
        if u.role=='admin':s.add(AuditLog(actor_id=u.id,target_id=u.id,action='admin_profile_change',reason='Authenticated profile change',request_id=request.state.request_id,result='succeeded'))
        return out(request,public_user(u))

    @app.post('/api/v1/account/email/verification',status_code=202,dependencies=[Depends(sensitive_limit)])
    def email_verification(request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        u=identity[0]
        if not u.email: fail(409,'email_required')
        if u.email_verified_at is not None: return out(request,{'accepted':True,'already_verified':True})
        delivery=app.state.reset_delivery
        if delivery is None or not callable(getattr(delivery,'deliver_verification',None)): fail(503,'verification_delivery_unavailable')
        token=secrets.token_urlsafe(32)
        token_hash=digest(token)
        u.email_verification_hash=token_hash
        u.email_verification_expires_at=now()+900
        uid,email=u.id,u.email
        s.commit()
        try: delivery.deliver_verification(uid,email,token,900)
        except Exception:
            with factory.begin() as failed:
                failed.execute(update(User).where(User.id==uid,User.email_verification_hash==token_hash).values(email_verification_hash=None,email_verification_expires_at=None))
                failed.add(SecurityEvent(request_id=request.state.request_id,code='verification_delivery_failed',actor_id=uid))
            fail(503,'verification_delivery_unavailable')
        return out(request,{'accepted':True,'already_verified':False})

    @app.post('/api/v1/account/email/verification/confirm',dependencies=[Depends(sensitive_limit)],response_model=AccountResponse)
    def confirm_email(body:EmailConfirm,request:Request,identity=Depends(current)):
        u=identity[0]
        if not u.email or not u.email_verification_hash or not u.email_verification_expires_at or u.email_verification_expires_at<=now() or not hmac.compare_digest(digest(body.token),u.email_verification_hash):
            fail(400,'invalid_verification')
        u.email_verified_at=now()
        u.email_verification_hash=None
        u.email_verification_expires_at=None
        return out(request,public_user(u))

    @app.post('/api/v1/account/mfa/enrollment',dependencies=[Depends(sensitive_limit)])
    def start_mfa(body:MFAEnrollStart,request:Request,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
        u,session=identity
        record_admin_attempt(request,u,u.id,'mfa_enrollment','Authenticated factor enrollment')
        if not verify_password(u.password_hash,body.password) or not verify_totp(u,body.otp,settings.mfa_key,now()):
            fail(401,'invalid_credentials')
        secret=base64.b32encode(secrets.token_bytes(20)).decode()
        u.mfa_pending_encrypted=Fernet(settings.mfa_key.encode()).encrypt(secret.encode()).decode()
        u.mfa_pending_session_id=session.id
        u.mfa_pending_expires_at=now()+300
        s.add(AuditLog(actor_id=u.id,target_id=u.id,action='mfa_enrollment',reason='Authenticated factor enrollment',request_id=request.state.request_id,result='succeeded'))
        # Delivered only over the authenticated HTTPS, no-store response; never logged.
        return out(request,{'secret':secret,'algorithm':'SHA1','digits':6,'period_seconds':30,'expires_in_seconds':300})

    @app.post('/api/v1/account/mfa/enrollment/confirm',dependencies=[Depends(sensitive_limit)])
    def confirm_mfa(body:MFAEnrollConfirm,request:Request,response:Response,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
        u,session=identity
        record_admin_attempt(request,u,u.id,'mfa_rotate','Authenticated factor rotation')
        t=now()
        if not verify_password(u.password_hash,body.password): fail(401,'invalid_credentials')
        if not u.mfa_pending_encrypted or u.mfa_pending_session_id!=session.id or not u.mfa_pending_expires_at or u.mfa_pending_expires_at<=t:
            fail(400,'invalid_enrollment')
        secret=Fernet(settings.mfa_key.encode()).decrypt(u.mfa_pending_encrypted.encode()).decode()
        step=t//30
        if not hmac.compare_digest(totp(secret,step),body.new_otp): fail(400,'invalid_enrollment')
        u.mfa_encrypted=u.mfa_pending_encrypted
        u.mfa_last_step=step
        revoke(s,u.id)
        invalidate_resets(s,u.id)
        s.add(AuditLog(actor_id=u.id,target_id=u.id,action='mfa_rotate',reason='Authenticated factor rotation',request_id=request.state.request_id,result='succeeded'))
        s.commit()
        clear_cookies(response)
        return out(request,{'mfa_enrolled':True,'reauthentication_required':True})

    def verified_destination(u):
        delivery=app.state.reset_delivery
        if delivery is None: return None
        # The account itself owns the verified address, never a caller-controlled destination.
        if u.email is not None:
            return u.email if u.email_verified_at is not None else None
        # Legacy username-based synthetic fixtures exist only in isolated test mode.
        if settings.mode=='test':
            try: return delivery.resolve_verified_destination(u.id,u.username)
            except Exception: return None
        return None

    @app.post('/api/v1/auth/password-reset',status_code=202)
    def reset_request(body:ResetRequest,request:Request,s:Session=Depends(db, scope="function")):
        throttle(request,'reset-request',5)
        u=s.scalar(select(User).where(User.email==body.email.lower() if body.email else User.username==body.username.lower()).with_for_update())
        # Never reveal account presence or accept an unverified email destination.
        if u and u.status=='active' and u.role=='user' and app.state.reset_delivery is not None:
            destination=verified_destination(u)
            if not destination: return out(request,{'accepted':True})
            token=secrets.token_urlsafe(32)
            s.execute(update(PasswordReset).where(PasswordReset.user_id==u.id,PasswordReset.used_at.is_(None)).values(used_at=now()))
            s.add(PasswordReset(user_id=u.id,token_hash=digest(token),expires_at=now()+900));s.commit()
            try: app.state.reset_delivery.deliver(u.id,destination,token,900)
            except Exception:
                # Delivery failure must not disclose account existence or leave a usable token.
                with factory.begin() as failed:
                    failed.execute(update(PasswordReset).where(PasswordReset.token_hash==digest(token)).values(used_at=now()))
                    failed.add(SecurityEvent(request_id=request.state.request_id,code='reset_delivery_failed',actor_id=u.id))
        return out(request,{'accepted':True})

    @app.post('/api/v1/auth/password-reset/confirm')
    def reset_confirm(body:ResetConfirm,request:Request,s:Session=Depends(db, scope="function")):
        throttle(request,'reset-confirm',10)
        token_hash=digest(body.token)
        user_id=s.scalar(select(PasswordReset.user_id).where(PasswordReset.token_hash==token_hash))
        u=s.scalar(select(User).where(User.id==user_id).with_for_update()) if user_id else None
        token=s.scalar(select(PasswordReset).where(PasswordReset.token_hash==token_hash).with_for_update()) if u else None
        if not u or u.status!='active' or u.role!='user' or not token or token.used_at is not None or token.expires_at<=now(): fail(400,'invalid_reset')
        invalidate_resets(s,u.id);u.password_hash=PH.hash(body.new_password);revoke(s,u.id)
        return out(request,{'password_changed':True})

    @app.post('/api/v1/admin/users/{user_id}/reset-password',status_code=202,dependencies=[Depends(sensitive_limit)])
    def admin_reset(user_id:UUID,body:AdminAction,request:Request,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
        actor=identity[0]; target_id=str(user_id)
        record_admin_attempt(request,actor,target_id,'reset_password',body.reason)
        if not verify_password(actor.password_hash,body.password) or not verify_totp(actor,body.otp,settings.mfa_key,now()): fail(401,'invalid_credentials')
        if not body.confirm or target_id==actor.id: fail(409,'confirmation_required')
        target=s.scalar(select(User).where(User.id==target_id).with_for_update())
        if not target: fail(404,'not_found')
        if target.role!='user' or target.status!='active': fail(409,'active_user_required')
        # A real verified delivery channel must be agreed before deployment.
        if app.state.reset_delivery is None: fail(503,'reset_delivery_unavailable')
        destination=verified_destination(target)
        if not destination: fail(503,'reset_delivery_unavailable')
        token=secrets.token_urlsafe(32)
        invalidate_resets(s,target.id)
        s.add(PasswordReset(user_id=target.id,token_hash=digest(token),expires_at=now()+900))
        revoke(s,target.id)
        s.commit()
        try: app.state.reset_delivery.deliver(target.id,destination,token,900)
        except Exception:
            with factory.begin() as failed:
                failed.execute(update(PasswordReset).where(PasswordReset.token_hash==digest(token)).values(used_at=now()))
                failed.add(SecurityEvent(request_id=request.state.request_id,code='admin_reset_delivery_failed',actor_id=actor.id))
            fail(503,'reset_delivery_unavailable')
        s.add(AuditLog(actor_id=actor.id,target_id=target.id,action='reset_password',reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,{'accepted':True})

    @app.post('/api/v1/admin/users',status_code=201,dependencies=[Depends(sensitive_limit)])
    def create_user(body:AdminCreate,request:Request,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
        actor=identity[0]
        record_admin_attempt(request,actor,actor.id,'create_user',body.reason)
        if not verify_password(actor.password_hash,body.admin_password) or not verify_totp(actor,body.otp,settings.mfa_key,now()): fail(401,'invalid_credentials')
        u=User(username=body.username.lower(),email=body.email.lower() if body.email else None,password_hash=PH.hash(body.password),role='user',status='active');s.add(u)
        try: s.flush();s.add(Quota(user_id=u.id));s.add(MockWallet(owner_id=u.id));s.flush()
        except IntegrityError: fail(409,'registration_unavailable')
        s.add(AuditLog(actor_id=actor.id,target_id=u.id,action='create',reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,public_user(u))

    @app.patch('/api/v1/admin/users/{user_id}/quota',dependencies=[Depends(sensitive_limit)])
    def patch_quota(user_id:str,body:QuotaPatch,request:Request,identity=Depends(permission('user.manage')),s:Session=Depends(db, scope="function")):
        actor=identity[0]
        record_admin_attempt(request,actor,user_id,'quota_update',body.reason)
        if not verify_password(actor.password_hash,body.password) or not verify_totp(actor,body.otp,settings.mfa_key,now()): fail(401,'invalid_credentials')
        if actor.id==user_id: fail(409,'self_management_blocked')
        target=s.scalar(select(User).where(User.id==user_id).with_for_update())
        if not target: fail(404,'not_found')
        if target.role=='admin' or target.status=='deleted': fail(409,'admin_or_deleted_target')
        q=s.get(Quota,user_id); used=usage(s,user_id)
        for k in QUOTA_FIELDS:
            value=getattr(body,k)
            if value is not None:
                if value<used[k]: fail(409,'quota_below_allocated')
                setattr(q,k,value)
        s.add(AuditLog(actor_id=actor.id,target_id=user_id,action='quota_update',reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,{k:getattr(q,k) for k in QUOTA_FIELDS})

    @app.post('/api/v1/admin/users/{user_id}/cleanup',status_code=202,dependencies=[Depends(sensitive_limit)])
    def cleanup(user_id:UUID,body:AdminAction,request:Request,identity=Depends(permission('resource.manage_all')),s:Session=Depends(db, scope="function")):
        actor=identity[0]; target_id=str(user_id)
        record_admin_attempt(request,actor,target_id,'mock_cleanup',body.reason)
        if not verify_password(actor.password_hash,body.password) or not verify_totp(actor,body.otp,settings.mfa_key,now()): fail(401,'invalid_credentials')
        if not body.confirm or target_id==actor.id: fail(409,'confirmation_required')
        target=s.scalar(select(User).where(User.id==target_id).with_for_update())
        if not target: fail(404,'not_found')
        if target.role!='user' or target.status!='deleted': fail(409,'deleted_user_required')
        # Only synthetic compute/image cleanup. User-authored files and ledger/audit remain retained.
        from backend.services.control import capacity_lock
        capacity_lock(s)
        rows=list(s.scalars(select(Resource).where(Resource.owner_id==target.id,Resource.state!='deleted').order_by(Resource.id)))
        compute=[r for r in rows if r.kind in {'vm','container'}]
        if any(r.state not in {'stopped','failed'} and not pending(s,r.id) for r in compute): fail(409,'stop_resources_first')
        candidates=compute if compute else [r for r in rows if r.kind=='image']
        jobs=[]
        for r in candidates:
            existing=pending(s,r.id)
            if existing: continue
            if r.state not in {'stopped','failed'}: fail(409,'resource_not_ready')
            j=enqueue(s,target.id,r,'delete','system-cleanup-'+secrets.token_hex(16),fingerprint('delete',r.id),True)
            jobs.append(j.id)
        s.add(AuditLog(actor_id=actor.id,target_id=target.id,action='mock_cleanup',reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,{'mock':True,'job_ids':jobs,'phase':'compute' if compute else 'images','retains_user_files_and_history':True,'physical_cleanup_available':False})

    @app.get('/api/v1/admin/users/{user_id}/delete-preview')
    def preview(user_id:str,request:Request,identity=Depends(permission('user.read')),s:Session=Depends(db, scope="function")):
        target=s.get(User,user_id)
        if not target: fail(404,'not_found')
        return out(request,{'user_id':user_id,'status':target.status,'allocated':usage(s,user_id),'preserves_files_and_history':True,'permanent_cleanup_available':False,'mock_cleanup_available':target.status=='deleted'})

    from backend.api.platform import register_platform
    def reauthorize(request,actor,body,action,target):
        record_admin_attempt(request,actor,target,action,body.reason)
        sensitive_limit(request)
        if not verify_password(actor.password_hash,body.password) or not verify_totp(actor,body.otp,settings.mfa_key,now()): fail(401,'invalid_credentials')
    register_platform(app,db,current,permission,out,fail,utc,reauthorize)
    if os.getenv("CHMOD_LOCAL_PORTAL")=="1":
        from integration.portal import register_portal
        from fastapi.routing import APIRoute
        app.router.route_class=APIRoute
        register_portal(app,settings,db,current,permission,out,fail)
        app.router.route_class=ContractRoute
    from backend.api.openapi_contract import attach_contract
    attach_contract(app)
    app.add_middleware(BodyLimit)
    return app


def app_factory():
    settings=Settings.from_env()
    app=create_app(settings)
    if settings.mode=='development':
        with app.state.engine.connect() as conn:
            if conn.execute(text('SELECT current_user')).scalar_one()!='chmod777_app':
                app.state.engine.dispose()
                raise RuntimeError('Public API requires chmod777_app database identity')
    return app
