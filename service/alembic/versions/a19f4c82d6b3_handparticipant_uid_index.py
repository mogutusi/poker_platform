"""Index HandParticipant by (uid, hand_id) for per-player hand history lookups."""

from alembic import op

revision = "a19f4c82d6b3"
down_revision = "e48ac3172b6d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_handparticipant_uid_hand", "handparticipant", ["uid", "hand_id"])


def downgrade() -> None:
    op.drop_index("ix_handparticipant_uid_hand", table_name="handparticipant")
