"""chip requests live in the db so they work from the lobby too (0117)

Revision ID: a7e5d0f4b634
Revises: f6d4c9e3a523
Create Date: 2026-12-20 23:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = 'a7e5d0f4b634'
down_revision: Union[str, Sequence[str], None] = 'f6d4c9e3a523'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'chiprequest',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uid', sa.Integer(), nullable=False),
        sa.Column('amount', sa.Integer(), nullable=False),
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolved_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['resolved_by'], ['user.id']),
        sa.ForeignKeyConstraint(['uid'], ['user.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_chiprequest_status'), 'chiprequest', ['status'], unique=False)
    op.create_index(op.f('ix_chiprequest_uid'), 'chiprequest', ['uid'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_chiprequest_uid'), table_name='chiprequest')
    op.drop_index(op.f('ix_chiprequest_status'), table_name='chiprequest')
    op.drop_table('chiprequest')
