"""Account retention markers, restricted worker health and history indexes."""
import time
from alembic import op
import sqlalchemy as sa

revision='0006_independent_closeout'
down_revision='0005_final_independent'
branch_labels=None
depends_on=None
INDEXES=(
    ('auth_sessions','ix_auth_expiry',['ended_at','last_activity','started_at']),
    ('notifications','ix_notification_history',['owner_id','created_at','id']),
    ('password_reset_tokens','ix_reset_expiry',['expires_at','id']),
    ('security_events','ix_security_history',['timestamp','id']),
    ('jobs','ix_job_history',['owner_id','created_at','id']),
    ('usage_events','ix_usage_history',['owner_id','occurred_at','id']),
    ('usage_events','ix_vm_usage_history',['resource_id','owner_id','occurred_at','id']),
    ('remote_sessions','ix_remote_history',['owner_id','expires_at','id']),
    ('mock_credits','ix_mock_credit_history',['owner_id','created_at','id']),
    ('mock_debits','ix_mock_debit_history',['owner_id','created_at','id']),
)
def upgrade():
    op.add_column('users',sa.Column('deleted_at',sa.BigInteger(),nullable=True))
    op.add_column('users',sa.Column('anonymized_at',sa.BigInteger(),nullable=True))
    # Unknown historical deletion dates get the conservative migration date.
    op.get_bind().execute(sa.text("UPDATE users SET deleted_at=:t WHERE status='deleted'"),{'t':int(time.time())})
    op.create_table('worker_heartbeats',sa.Column('id',sa.String(36),primary_key=True),sa.Column('last_seen',sa.BigInteger(),nullable=False))
    for table,name,cols in INDEXES:op.create_index(name,table,cols)

def downgrade():
    if op.get_bind().execute(sa.text('SELECT count(*) FROM users WHERE anonymized_at IS NOT NULL')).scalar_one():
        raise RuntimeError('Downgrade blocked: account anonymization history would be lost')
    for table,name,_ in reversed(INDEXES):op.drop_index(name,table_name=table)
    op.drop_table('worker_heartbeats')
    op.drop_column('users','anonymized_at')
    op.drop_column('users','deleted_at')
