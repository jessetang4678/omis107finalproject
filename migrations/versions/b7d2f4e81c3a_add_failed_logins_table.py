"""add failed_logins table (login lockout)

Revision ID: b7d2f4e81c3a
Revises: a3c9e1f7b2d4
Create Date: 2026-11-30 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7d2f4e81c3a'
down_revision = 'a3c9e1f7b2d4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('failed_logins',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('username_lower', sa.String(length=30), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('failed_logins', schema=None) as batch_op:
        batch_op.create_index('ix_failed_logins_username_created', ['username_lower', 'created_at'], unique=False)


def downgrade():
    with op.batch_alter_table('failed_logins', schema=None) as batch_op:
        batch_op.drop_index('ix_failed_logins_username_created')

    op.drop_table('failed_logins')
