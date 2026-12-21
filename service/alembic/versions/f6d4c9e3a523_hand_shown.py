"""cards other players saw: auto-shown at showdown or shown between hands (0116)

Revision ID: f6d4c9e3a523
Revises: e5c3b8d2f412
Create Date: 2026-12-20 23:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision: str = 'f6d4c9e3a523'
down_revision: Union[str, Sequence[str], None] = 'e5c3b8d2f412'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'handshown',
        sa.Column('hand_id', sa.Integer(), nullable=False),
        sa.Column('uid', sa.Integer(), nullable=False),
        sa.Column('cards', sqlmodel.sql.sqltypes.AutoString(length=4), nullable=False),
        sa.ForeignKeyConstraint(['hand_id'], ['handrecord.id']),
        sa.ForeignKeyConstraint(['uid'], ['user.id']),
        sa.PrimaryKeyConstraint('hand_id', 'uid'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('handshown')
