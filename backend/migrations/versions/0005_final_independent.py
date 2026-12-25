"""Account verification, protected container config, mock pricing version and credit policy.

Do not expose plaintext on downgrade. Data-bearing downgrades are intentionally
blocked where dropping security or pricing metadata would lose information.
"""
import os
import time
import sqlalchemy as sa
from alembic import op

revision = '0005_final_independent'
down_revision = '0004_completion'
branch_labels = None
depends_on = None

FIELDS = (
    ('email', sa.String(254)), ('email_verified_at', sa.BigInteger()),
    ('email_verification_hash', sa.String(64)), ('email_verification_expires_at', sa.BigInteger()),
    ('mfa_pending_encrypted', sa.Text()), ('mfa_pending_session_id', sa.String(36)),
    ('mfa_pending_expires_at', sa.BigInteger()),
)

def resource_table():
    return sa.table('resources', sa.column('id',sa.String), sa.column('owner_id',sa.String),
                    sa.column('name',sa.String), sa.column('kind',sa.String), sa.column('config',sa.JSON))

def upgrade():
    if op.get_context().as_sql:
        raise RuntimeError('Online migration required for protected legacy configuration')
    bind = op.get_bind()
    resources=resource_table()
    containers=list(bind.execute(sa.select(resources).where(resources.c.kind=='container')).mappings())
    # Use separately configured persistent key; do not log, store or guess it.
    if containers:
        from backend.security.container_secrets import checked_key, protect_config, container_fingerprint
        key=checked_key(os.getenv('CONTAINER_SECRET_KEY'))
        jobs=sa.table('jobs',sa.column('resource_id',sa.String),sa.column('operation',sa.String),sa.column('fingerprint',sa.String))
        for row in containers:
            config=row['config']
            if 'environment_encrypted' in config:
                raise RuntimeError('Unexpected protected configuration at revision 0004')
            protected=protect_config(key,row['owner_id'],row['id'],config)
            bind.execute(resources.update().where(resources.c.id==row['id']).values(config=protected))
            # Rekey old create fingerprints, including any low-entropy environment data.
            # If old config/name changed since creation the old retry fails closed (409).
            fp=container_fingerprint(key,row['owner_id'],'create',row['name'],config)
            bind.execute(jobs.update().where(jobs.c.resource_id==row['id'],jobs.c.operation=='create').values(fingerprint=fp))
    for name,typ in FIELDS:
        op.add_column('users',sa.Column(name,typ,nullable=True))
    op.create_index('ix_users_email','users',['email'],unique=True)
    op.add_column('mock_pricing',sa.Column('version',sa.Integer(),nullable=False,server_default='1'))
    # All previous wallets are explicitly synthetic. Preserve posted credit/debit deltas.
    op.execute(sa.text('UPDATE mock_wallets SET balance_milli=balance_milli+900000'))
    # Previously issued reset links were not bound to a verified local email.
    bind.execute(sa.text('UPDATE password_reset_tokens SET used_at=:t WHERE used_at IS NULL'),{'t':int(time.time())})

def downgrade():
    if op.get_context().as_sql:
        raise RuntimeError('Online migration required')
    bind=op.get_bind()
    resources=resource_table()
    if bind.execute(sa.select(sa.func.count()).select_from(sa.text('users')).where(sa.text('email IS NOT NULL OR mfa_pending_encrypted IS NOT NULL'))).scalar_one():
        raise RuntimeError('Downgrade blocked: account verification or enrollment data exists')
    if bind.execute(sa.select(sa.func.count()).select_from(resources).where(resources.c.kind=='container')).scalar_one():
        raise RuntimeError('Downgrade blocked: protected container data must not be exposed to the older API')
    if bind.execute(sa.text('SELECT count(*) FROM mock_pricing WHERE version>1')).scalar_one():
        raise RuntimeError('Downgrade blocked: pricing version history would be lost')
    if bind.execute(sa.text('SELECT count(*) FROM mock_wallets WHERE balance_milli<900000')).scalar_one():
        raise RuntimeError('Downgrade blocked: cannot reverse synthetic initial credit safely')
    op.execute(sa.text('UPDATE mock_wallets SET balance_milli=balance_milli-900000'))
    op.drop_column('mock_pricing','version')
    op.drop_index('ix_users_email',table_name='users')
    for name,_ in reversed(FIELDS):
        op.drop_column('users',name)
