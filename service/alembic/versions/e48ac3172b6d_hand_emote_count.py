"""Keep per-player emote usage with each settled hand."""

from alembic import op
import sqlalchemy as sa

revision = "e48ac3172b6d"
down_revision = "c81e6f3a92b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "handemotecount",
        sa.Column("hand_id", sa.Integer(), sa.ForeignKey("handrecord.id"), primary_key=True),
        sa.Column("uid", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("emote", sa.String(32), primary_key=True),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.CheckConstraint("count > 0", name="ck_handemotecount_positive"),
    )
    op.create_index("ix_handemotecount_uid_hand", "handemotecount", ["uid", "hand_id"])


def downgrade() -> None:
    if op.get_context().as_sql or op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM handemotecount)")):
        raise RuntimeError("Cannot discard collected emote usage. Restore the matching backup.")
    op.drop_table("handemotecount")
