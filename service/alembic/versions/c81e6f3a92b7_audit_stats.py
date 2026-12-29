"""Track thinking time and seven-deuce wins from settled hand audits."""

from alembic import op
import sqlalchemy as sa

revision = "c81e6f3a92b7"
down_revision = "9a73f28e40cb"
branch_labels = None
depends_on = None

_TABLES = ("playerhandstat", "positiontotal", "monthlytotal")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("think_us", sa.BigInteger(), nullable=False, server_default="0"))
        op.add_column(table, sa.Column("think_samples", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("playerhandstat", sa.Column("seven_deuce_win", sa.Integer(), nullable=True))
    for table in ("positiontotal", "monthlytotal"):
        op.add_column(table, sa.Column("seven_deuce_wins", sa.Integer(), nullable=False, server_default="0"))
        op.add_column(table, sa.Column("seven_deuce_hands", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("statprogress", sa.Column("audit_pending", sa.Integer(), nullable=False, server_default="0"))
    # 已有审计的旧手才需要补算。尚未投影的手牌会走正常增量路径。
    op.execute(sa.text(
        "UPDATE statprogress SET audit_pending = COALESCE("
        "(SELECT MAX(hand_id) FROM handaudit WHERE hand_id <= statprogress.through), 0) WHERE id = 1"
    ))


def downgrade() -> None:
    # 原始审计保留，再次升级时可重建。
    op.drop_column("statprogress", "audit_pending")
    for table in ("positiontotal", "monthlytotal"):
        op.drop_column(table, "seven_deuce_hands")
        op.drop_column(table, "seven_deuce_wins")
    op.drop_column("playerhandstat", "seven_deuce_win")
    for table in _TABLES:
        op.drop_column(table, "think_samples")
        op.drop_column(table, "think_us")
