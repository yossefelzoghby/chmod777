from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import String, Integer, BigInteger, Boolean, ForeignKey, CheckConstraint, Text, Index
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def uid() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = 'users'
    __table_args__ = (CheckConstraint("role IN ('user','admin')"), CheckConstraint("status IN ('active','inactive','deleted')"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True)
    email_verified_at: Mapped[int | None] = mapped_column(BigInteger)
    email_verification_hash: Mapped[str | None] = mapped_column(String(64))
    email_verification_expires_at: Mapped[int | None] = mapped_column(BigInteger)
    mfa_pending_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_pending_session_id: Mapped[str | None] = mapped_column(String(36))
    mfa_pending_expires_at: Mapped[int | None] = mapped_column(BigInteger)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(16), default='user', nullable=False)
    status: Mapped[str] = mapped_column(String(16), default='active', nullable=False)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now, nullable=False)
    last_login: Mapped[int | None] = mapped_column(BigInteger)
    deleted_at: Mapped[int | None] = mapped_column(BigInteger)
    anonymized_at: Mapped[int | None] = mapped_column(BigInteger)
    mfa_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_last_step: Mapped[int] = mapped_column(BigInteger, default=-1, nullable=False)


class AuthSession(Base):
    __tablename__ = 'auth_sessions'
    __table_args__ = (Index('ix_auth_expiry','ended_at','last_activity','started_at'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[int] = mapped_column(BigInteger, default=now, nullable=False)
    last_activity: Mapped[int] = mapped_column(BigInteger, default=now, nullable=False)
    ended_at: Mapped[int | None] = mapped_column(BigInteger)


class Quota(Base):
    __tablename__ = 'resource_quotas'
    __table_args__ = tuple(CheckConstraint(f'{x} >= 0') for x in ('vms','containers','vcpu','ram_mib','disk_gib','remote_sessions'))
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), primary_key=True)
    vms: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    containers: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    vcpu: Mapped[int] = mapped_column(Integer, default=8, nullable=False)
    ram_mib: Mapped[int] = mapped_column(Integer, default=16384, nullable=False)
    disk_gib: Mapped[int] = mapped_column(Integer, default=200, nullable=False)
    remote_sessions: Mapped[int] = mapped_column(Integer, default=3, nullable=False)


class AuditLog(Base):
    __tablename__ = 'audit_logs'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    actor_id: Mapped[str] = mapped_column(ForeignKey('users.id'), nullable=False)
    target_id: Mapped[str] = mapped_column(ForeignKey('users.id'), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    request_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    timestamp: Mapped[int] = mapped_column(BigInteger, default=now, nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)


class RateBucket(Base):
    __tablename__ = 'rate_buckets'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)

# One inventory table for common ownership, state and quota rules. Kind-specific
# validated configurations are immutable JSON; runtime identities are private.
from sqlalchemy import JSON, UniqueConstraint

class Resource(Base):
    __tablename__ = 'resources'
    __table_args__ = (CheckConstraint("kind IN ('vm','container','image','dockerfile')"), CheckConstraint("state IN ('creating','stopped','running','paused','failed','deleting','deleted')"), Index('ix_resources_owner_kind_state','owner_id','kind','state'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(String(16), default='creating', nullable=False)
    config: Mapped[dict] = mapped_column(JSON, nullable=False)
    engine_ref: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)

class Job(Base):
    __tablename__ = 'jobs'
    __table_args__ = (UniqueConstraint('owner_id','idempotency_key'), CheckConstraint("state IN ('pending','running','succeeded','failed','cancelled')"), Index('ix_jobs_state_created','state','created_at'),Index('ix_job_history','owner_id','created_at','id'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    resource_id: Mapped[str | None] = mapped_column(ForeignKey('resources.id'), index=True)
    operation: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), default='pending')
    idempotency_key: Mapped[str] = mapped_column(String(100))
    fingerprint: Mapped[str] = mapped_column(String(64))
    operation_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    system_action: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)
    finished_at: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(String(64))

class JobEvent(Base):
    __tablename__ = 'job_events'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    job_id: Mapped[str] = mapped_column(ForeignKey('jobs.id'), index=True)
    state: Mapped[str] = mapped_column(String(16))
    timestamp: Mapped[int] = mapped_column(BigInteger, default=now)

class UsageEvent(Base):
    __tablename__ = 'usage_events'
    __table_args__ = (UniqueConstraint('resource_id','source_sequence',name='uq_usage_resource_sequence'),Index('ix_usage_history','owner_id','occurred_at','id'),Index('ix_vm_usage_history','resource_id','owner_id','occurred_at','id'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'))
    resource_type: Mapped[str] = mapped_column(String(16))
    event_type: Mapped[str] = mapped_column(String(32))
    state_before: Mapped[str] = mapped_column(String(16))
    state_after: Mapped[str] = mapped_column(String(16))
    allocation: Mapped[dict] = mapped_column(JSON)
    occurred_at: Mapped[int] = mapped_column(BigInteger, default=now)
    job_id: Mapped[str] = mapped_column(ForeignKey('jobs.id'), unique=True)
    source_sequence: Mapped[int | None] = mapped_column(BigInteger,nullable=True)

class Notification(Base):
    __tablename__ = 'notifications'
    __table_args__ = (Index('ix_notification_history','owner_id','created_at','id'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    code: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[str | None] = mapped_column(ForeignKey('jobs.id'))
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)

class PasswordReset(Base):
    __tablename__ = 'password_reset_tokens'
    __table_args__ = (Index('ix_reset_expiry','expires_at','id'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[int] = mapped_column(BigInteger)
    used_at: Mapped[int | None] = mapped_column(BigInteger)

class RemoteSession(Base):
    __tablename__ = 'remote_sessions'
    __table_args__ = (CheckConstraint("method IN ('ssh','vnc','terminal')",name='ck_remote_method'),CheckConstraint('started_at IS NULL OR (consumed_at IS NOT NULL AND last_activity IS NOT NULL AND last_activity >= started_at)',name='ck_remote_activity'),CheckConstraint('ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at',name='ck_remote_end'),CheckConstraint('duration_seconds IS NULL OR duration_seconds >= 0',name='ck_remote_duration'),Index('ix_remote_owner_live','owner_id','revoked_at','expires_at'),Index('ix_remote_history','owner_id','expires_at','id'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'))
    auth_session_id: Mapped[str] = mapped_column(ForeignKey('auth_sessions.id'))
    method: Mapped[str] = mapped_column(String(16))
    ticket_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[int] = mapped_column(BigInteger)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)

    consumed_at: Mapped[int | None] = mapped_column(BigInteger)
    started_at: Mapped[int | None] = mapped_column(BigInteger)
    last_activity: Mapped[int | None] = mapped_column(BigInteger)
    ended_at: Mapped[int | None] = mapped_column(BigInteger)
    disconnect_reason: Mapped[str | None] = mapped_column(String(64))
    duration_seconds: Mapped[int | None] = mapped_column(BigInteger)

class MockRuntime(Base):
    __tablename__ = 'mock_runtime_state'
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'), primary_key=True)
    state: Mapped[str] = mapped_column(String(16))
    engine_ref: Mapped[str] = mapped_column(String(100), unique=True)

class SecurityEvent(Base):
    __tablename__ = 'security_events'
    __table_args__ = (Index('ix_security_history','timestamp','id'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    request_id: Mapped[str] = mapped_column(String(36), index=True)
    code: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str | None] = mapped_column(ForeignKey('users.id'),index=True)
    timestamp: Mapped[int] = mapped_column(BigInteger, default=now)

class OSTemplate(Base):
    __tablename__ = 'os_templates'
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

class ImageAccess(Base):
    __tablename__ = 'image_access'
    image_id: Mapped[str] = mapped_column(ForeignKey('resources.id'),primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'),primary_key=True)

class TenantNetwork(Base):
    __tablename__ = 'tenant_networks'
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'),index=True)
    name: Mapped[str] = mapped_column(String(100))
    enabled: Mapped[bool] = mapped_column(Boolean,default=True)

class VMDisk(Base):
    __tablename__ = 'vm_disks'
    __table_args__ = (CheckConstraint('size_gib > 0'),)
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'),primary_key=True)
    size_gib: Mapped[int] = mapped_column(Integer)

class ContainerVolume(Base):
    __tablename__ = 'container_volumes'
    __table_args__ = (CheckConstraint('size_gib > 0'),UniqueConstraint('resource_id','name'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uid)
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'),index=True)
    name: Mapped[str] = mapped_column(String(100))
    target: Mapped[str] = mapped_column(String(255))
    size_gib: Mapped[int] = mapped_column(Integer)

class TenantRuntimeIdentity(Base):
    __tablename__ = 'tenant_runtime_identities'
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'),primary_key=True)
    runtime_ref: Mapped[str] = mapped_column(String(100),unique=True)

class Reservation(Base):
    __tablename__ = 'resource_reservations'
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'),primary_key=True)
    allocation: Mapped[dict] = mapped_column(JSON)
    released_at: Mapped[int | None] = mapped_column(BigInteger)

class MockWallet(Base):
    __tablename__ = 'mock_wallets'
    __table_args__ = (CheckConstraint('balance_milli >= 0'),)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'),primary_key=True)
    balance_milli: Mapped[int] = mapped_column(BigInteger,default=1000000)

class MockCredit(Base):
    __tablename__ = 'mock_credits'
    __table_args__ = (CheckConstraint('amount_milli > 0'),UniqueConstraint('actor_id','idempotency_key'),Index('ix_mock_credit_history','owner_id','created_at','id'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'),index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey('users.id'))
    amount_milli: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[int] = mapped_column(BigInteger,default=now)
    request_id: Mapped[str] = mapped_column(String(36),unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(100))

class MockPricing(Base):
    __tablename__ = 'mock_pricing'
    __table_args__ = (CheckConstraint('rate_milli >= 0'),)
    id: Mapped[str] = mapped_column(String(32),primary_key=True)
    rate_milli: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default='1')

class BillingDelivery(Base):
    """Durable consumer acknowledgement, not a financial ledger."""
    __tablename__ = 'billing_delivery'
    event_id: Mapped[str] = mapped_column(ForeignKey('usage_events.id'),primary_key=True)
    delivered_at: Mapped[int] = mapped_column(BigInteger,default=now)


class MockDebit(Base):
    """Externally supplied synthetic posted charge; not a metering engine."""
    __tablename__ = 'mock_debits'
    __table_args__ = (CheckConstraint('amount_milli > 0',name='ck_mock_debit_positive'),Index('ix_mock_debit_history','owner_id','created_at','id'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True,default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey('users.id'),index=True)
    amount_milli: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger,default=now)

class WorkerHeartbeat(Base):
    """Internal health marker; not a credential or a provider address."""
    __tablename__='worker_heartbeats'
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    last_seen: Mapped[int] = mapped_column(BigInteger,nullable=False)
