"""chip grants ledger: admin adds chips for players (0115)

Revision ID: e5c3b8d2f412
Revises: d4b2a9c1e311
Create Date: 2026-12-20 22:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = 'e5c3b8d2f412'
down_revision: Union[str, Sequence[str], None] = 'd4b2a9c1e311'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'chipgrant',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('grant_key', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
        sa.Column('admin_uid', sa.Integer(), nullable=False),
        sa.Column('target_uid', sa.Integer(), nullable=False),
        sa.Column('amount', sa.Integer(), nullable=False),
        sa.Column('room', sqlmodel.sql.sqltypes.AutoString(length=128), nullable=False),
        sa.Column('applied', sqlmodel.sql.sqltypes.AutoString(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['admin_uid'], ['user.id']),
        sa.ForeignKeyConstraint(['target_uid'], ['user.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_chipgrant_grant_key'), 'chipgrant', ['grant_key'], unique=True)
    op.create_index(op.f('ix_chipgrant_target_uid'), 'chipgrant', ['target_uid'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_chipgrant_target_uid'), table_name='chipgrant')
    op.drop_index(op.f('ix_chipgrant_grant_key'), table_name='chipgrant')
    op.drop_table('chipgrant')
