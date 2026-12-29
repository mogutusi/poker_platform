"""Allow bounded animated WebP blobs. Business limits are validated in GameConfig."""

import sqlalchemy as sa
from alembic import context, op

revision = "7cd4e20c351a"
down_revision = "f9a02c781eb4"
branch_labels = None
depends_on = None


def _limit(ceiling: int) -> None:
    with op.batch_alter_table("mediablob") as batch:
        batch.drop_constraint("ck_mediablob_bytes", type_="check")
        batch.create_check_constraint("ck_mediablob_bytes", f"length(content) BETWEEN 1 AND {ceiling}")


def upgrade() -> None:
    _limit(1048576)


def downgrade() -> None:
    if context.is_offline_mode() or op.get_bind().scalar(sa.text(
        "SELECT EXISTS(SELECT 1 FROM mediablob WHERE length(content) > 40960)"
    )):
        raise RuntimeError("Export or shrink large images before reverting the media limit")
    _limit(40960)
