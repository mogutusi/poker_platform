"""Store each player's private cards alongside their per-hand statistics."""

from alembic import op
import sqlalchemy as sa

revision = "4b918f52cb06"
down_revision = "6e7dab3f91c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("playerhandstat", sa.Column("hole_cards", sa.String(4), nullable=True))
    op.add_column("statprogress", sa.Column("hole_cards_pending", sa.Integer(), nullable=False, server_default="0"))
    # 只登记已经汇总过的历史范围，避免在迁移事务中重写全部玩家记录。之后的新手牌直接写入。
    op.execute(sa.text("UPDATE statprogress SET hole_cards_pending = through WHERE id = 1"))


def downgrade() -> None:
    # 原始 handparticipantdetail 不变。再次升级时从原始数据补齐。
    with op.batch_alter_table("statprogress") as progress:
        progress.drop_column("hole_cards_pending")
    with op.batch_alter_table("playerhandstat") as stats:
        stats.drop_column("hole_cards")
