"""Track issuance and withdrawals and verify existing wallet balances."""
from alembic import context, op
import sqlalchemy as sa

from app.db.supply_v1 import INITIALIZE

revision = "57d30a86bd32"
down_revision = "f0b384b84588"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chipsupply",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("opening", sa.BigInteger(), nullable=False),
        sa.Column("issued", sa.BigInteger(), nullable=False),
        sa.Column("withdrawn", sa.BigInteger(), nullable=False),
        sa.Column("legacy", sa.Boolean(), nullable=False),
        sa.Column("baseline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True)),
        sa.Column("frozen_reason", sa.String(64)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="ck_chipsupply_singleton"),
    )
    op.execute(sa.text(INITIALIZE))


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Supply downgrade requires an online check")
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM chipsupply WHERE opening <> 0 OR issued <> 0 OR withdrawn <> 0 "
        "OR frozen_at IS NOT NULL OR reviewed_at IS NOT NULL"
    )).first():
        raise RuntimeError("Cannot discard chip supply or reconciliation records")
    op.drop_table("chipsupply")
