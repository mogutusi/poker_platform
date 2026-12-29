"""Bind this database to a purpose and record server-side controls and storage samples."""
from alembic import op
import sqlalchemy as sa

from app import gameconfig

revision = "f9a02c781eb4"
down_revision = "8c29fb23a9d5"
branch_labels = None
depends_on = None


def upgrade():
    mode = gameconfig.OPERATION_MODE
    if mode == "trial":
        if op.get_context().as_sql:
            raise RuntimeError("Trial initialization requires an online migration of an empty database")
        database = op.get_bind()
        if database.scalar(sa.text('SELECT EXISTS (SELECT 1 FROM "user") OR EXISTS (SELECT 1 FROM handrecord)')):
            raise RuntimeError("Create a separate empty trial database")
    policy = op.create_table(
        "deploymentstate",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("initial_points", sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_deployment_singleton"),
        sa.CheckConstraint("mode IN ('trial','live')", name="ck_deployment_mode"),
    )
    initial = gameconfig.TRIAL_INITIAL_POINTS if mode == "trial" else 0
    op.bulk_insert(policy, [{"id": 1, "mode": mode, "initial_points": initial}])
    op.create_table(
        "accountaction",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("uid", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("disabled", sa.Boolean(), nullable=False),
        sa.Column("operator", sa.String(128), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_accountaction_uid_id", "accountaction", ["uid", "id"])
    op.create_table(
        "capacitysample",
        sa.Column("day", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("db_bytes", sa.BigInteger(), nullable=False),
        sa.Column("free_bytes", sa.BigInteger(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("latest_hand_id", sa.Integer(), nullable=False),
    )


def downgrade():
    # 回滚会丢失停用记录或让试运营库失去用途约束，禁止降级已有业务数据的库。
    if op.get_context().as_sql or op.get_bind().scalar(sa.text(
        'SELECT EXISTS (SELECT 1 FROM "user") OR EXISTS (SELECT 1 FROM accountaction)'
    )):
        raise RuntimeError("Restore a verified backup to roll back a populated deployment")
    op.drop_table("capacitysample")
    op.drop_table("accountaction")
    op.drop_table("deploymentstate")
