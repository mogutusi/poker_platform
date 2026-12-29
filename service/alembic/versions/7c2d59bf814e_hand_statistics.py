"""Incremental per-player opportunities and rival shares.

Revision ID: 7c2d59bf814e
Revises: a7e5d0f4b634
"""

from alembic import op
import sqlalchemy as sa


revision = "7c2d59bf814e"
down_revision = "a7e5d0f4b634"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 仅建结构。旧库由统计读路径按已提交的 hand_id 分批补齐，与 create_all 路径一致。
    op.create_table(
        "playerhandstat",
        sa.Column("hand_id", sa.Integer(), sa.ForeignKey("handrecord.id"), primary_key=True),
        sa.Column("uid", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("net", sa.Integer(), nullable=False),
        sa.Column("net_bb", sa.Float()),
        sa.Column("showed", sa.Boolean(), nullable=False),
        sa.Column("position", sa.String(8)),
        sa.Column("combo", sa.String(3)),
        sa.Column("recorded_vpip", sa.Integer()),
        sa.Column("vpip", sa.Integer()),
        sa.Column("pfr", sa.Integer()),
        sa.Column("three_bet", sa.Integer()),
        sa.Column("fold_to_three_bet", sa.Integer()),
        sa.Column("cbet", sa.Integer()),
        sa.Column("saw_flop", sa.Integer()),
        sa.Column("wtsd", sa.Integer()),
        sa.Column("wsd", sa.Integer()),
        sa.Column("wwsf", sa.Integer()),
        sa.Column("aggressive", sa.Integer(), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False),
    )
    op.create_index("ix_playerhandstat_uid_time", "playerhandstat", ["uid", "end_time"])
    op.create_index("ix_playerhandstat_uid_hand", "playerhandstat", ["uid", "hand_id"])
    op.create_index("ix_playerhandstat_end_time", "playerhandstat", ["end_time"])
    op.create_table(
        "rivalshare",
        sa.Column("hand_id", sa.Integer(), sa.ForeignKey("handrecord.id"), primary_key=True),
        sa.Column("winner", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("loser", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("amount", sa.Float(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("rivalshare")
    op.drop_table("playerhandstat")
