"""Keep the public daily login notice stable across restarts and CLI calls."""
from alembic import op
import sqlalchemy as sa

revision = "23bfde908d54"
down_revision = "7cd4e20c351a"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dailycode",
        sa.Column("day", sa.String(10), primary_key=True),
        sa.Column("code", sa.String(16), nullable=False),
    )


def downgrade():
    op.drop_table("dailycode")
