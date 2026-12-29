"""Database identity for the persistent recovery directory."""
from alembic import op
import sqlalchemy as sa

revision = "6e7dab3f91c2"
down_revision = "23bfde908d54"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recoverybinding",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("database_uuid", sa.String(36), nullable=False),
        sa.Column("bound", sa.Boolean(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_recoverybinding_singleton"),
    )
    # 数据库执行时生成，避免离线 SQL 在多套部署中重复使用同一个标识。
    identity = ("CAST(gen_random_uuid() AS text)" if op.get_context().dialect.name == "postgresql" else
                "lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)),2) "
                "|| '-8' || substr(hex(randomblob(2)),2) || '-' || hex(randomblob(6)))")
    op.execute(sa.text(f"INSERT INTO recoverybinding (id, database_uuid, bound) VALUES (1, {identity}, FALSE)"))


def downgrade():
    if op.get_context().as_sql or not op.get_bind().scalar(sa.text(
        "SELECT 1 FROM recoverybinding WHERE id = 1 AND NOT bound"
    )):
        raise RuntimeError("Do not discard a missing or bound recovery identity. Restore the matching backup.")
    op.drop_table("recoverybinding")
