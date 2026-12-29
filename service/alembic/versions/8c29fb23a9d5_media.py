"""Store sanitized avatars, shared emotes and private favorites.

Revision ID: 8c29fb23a9d5
Revises: 57d30a86bd32
"""

import sqlalchemy as sa
from alembic import context, op

revision = "8c29fb23a9d5"
down_revision = "57d30a86bd32"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mediaimage",
        sa.Column("id", sa.String(26), primary_key=True),
        sa.Column("owner_uid", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("kind", sa.String(6), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('avatar', 'emote')", name="ck_mediaimage_kind"),
    )
    op.create_index("ix_mediaimage_owner_uid", "mediaimage", ["owner_uid"])
    op.create_index(
        "uq_mediaimage_avatar", "mediaimage", ["owner_uid"], unique=True,
        postgresql_where=sa.text("kind = 'avatar'"), sqlite_where=sa.text("kind = 'avatar'"),
    )
    op.create_table(
        "mediablob",
        sa.Column("id", sa.String(26), sa.ForeignKey("mediaimage.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("length(content) BETWEEN 1 AND 40960", name="ck_mediablob_bytes"),
    )
    op.create_table(
        "mediafavorite",
        sa.Column("uid", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("emote", sa.String(32), primary_key=True),
    )
    op.create_index("ix_mediafavorite_emote", "mediafavorite", ["emote"])


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Media downgrade requires an online check")
    connection = op.get_bind()
    for table in ("mediaimage", "mediablob", "mediafavorite"):
        if connection.scalar(sa.select(sa.literal(1)).select_from(sa.table(table)).limit(1)):
            raise RuntimeError("Export and remove existing media and favorites before downgrading")
    op.drop_table("mediafavorite")
    op.drop_table("mediablob")
    op.drop_table("mediaimage")
