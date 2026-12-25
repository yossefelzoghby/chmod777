"""Typed job payload and synthetic billing fixtures, no real ledger."""
from alembic import op
import sqlalchemy as sa
revision='0004_completion'
down_revision='0003_review'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('jobs',sa.Column('operation_payload',sa.JSON(),nullable=True))
    with op.batch_alter_table('usage_events') as batch:
        batch.add_column(sa.Column('source_sequence',sa.BigInteger(),nullable=True))
        batch.create_unique_constraint('uq_usage_resource_sequence',['resource_id','source_sequence'])
    op.create_table('mock_debits',sa.Column('id',sa.String(36),primary_key=True),sa.Column('owner_id',sa.String(36),sa.ForeignKey('users.id'),nullable=False),sa.Column('amount_milli',sa.BigInteger(),nullable=False),sa.Column('created_at',sa.BigInteger(),nullable=False),sa.CheckConstraint('amount_milli > 0',name='ck_mock_debit_positive'))
    op.create_index('ix_mock_debits_owner_id','mock_debits',['owner_id'])

def downgrade():
    op.drop_index('ix_mock_debits_owner_id',table_name='mock_debits')
    op.drop_table('mock_debits')
    with op.batch_alter_table('usage_events') as batch:
        batch.drop_constraint('uq_usage_resource_sequence',type_='unique')
        batch.drop_column('source_sequence')
    with op.batch_alter_table('jobs') as batch: batch.drop_column('operation_payload')
