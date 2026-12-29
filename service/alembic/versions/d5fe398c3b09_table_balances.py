"""Durable, recoverable table balances and idempotent receipts."""

from alembic import op
import sqlalchemy as sa

revision = "d5fe398c3b09"
down_revision = "7c2d59bf814e"
branch_labels = depends_on = None


def upgrade() -> None:
    # 旧版存在检查后并发提交的窗口。遇到历史冲突应由管理员核对，不能替用户撤销申请。
    if op.get_bind().scalar(sa.text(
        "SELECT COUNT(*) FROM (SELECT uid FROM chiprequest WHERE status='pending' "
        "GROUP BY uid HAVING COUNT(*) > 1) AS duplicate_requests"
    )):
        raise RuntimeError("Resolve duplicate pending chip requests before upgrading")
    op.create_index(
        "uq_chiprequest_pending_uid", "chiprequest", ["uid"], unique=True,
        sqlite_where=sa.text("status = 'pending'"), postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "tablebalance",
        sa.Column("uid", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True, autoincrement=False),
        sa.Column("room", sa.String(128), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
    )
    op.create_table(
        "balancereceipt",
        sa.Column("operation_id", sa.String(64), primary_key=True),
        sa.Column("room", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changes", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM tablebalance")):
        raise RuntimeError("Close tables and recover balances before downgrading")
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM chiprequest WHERE status = 'issuing'")):
        raise RuntimeError("Finish pending grants before downgrading")
    op.drop_index("uq_chiprequest_pending_uid", table_name="chiprequest")
    op.drop_table("balancereceipt")
    op.drop_table("tablebalance")
