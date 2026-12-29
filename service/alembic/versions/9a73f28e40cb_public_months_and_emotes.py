"""Store per-hand emote counts, public monthly totals and a credit ledger index."""

from alembic import op
import sqlalchemy as sa

revision = "9a73f28e40cb"
down_revision = "4b918f52cb06"
branch_labels = None
depends_on = None

_CREDIT = "kind = 'initial_credit'"
_RATIOS = ("recorded_vpip", "vpip", "pfr", "three_bet", "fold_to_three_bet", "cbet",
           "saw_flop", "wtsd", "wsd", "wwsf")


def _emote_counts():
    return (
        sa.Column("emotes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("emote_hands", sa.Integer(), nullable=False, server_default="0"),
    )


def upgrade() -> None:
    # 旧手没有观测值，不能把未采集的手数作为分母。
    for table in ("handparticipantdetail", "playerhandstat"):
        op.add_column(table, sa.Column("emotes", sa.Integer(), nullable=True))
    for column in _emote_counts():
        op.add_column("positiontotal", column)
    op.create_table(
        "monthlytotal",
        sa.Column("month", sa.Integer(), primary_key=True),
        sa.Column("uid", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("hands", sa.Integer(), nullable=False),
        sa.Column("net", sa.BigInteger(), nullable=False),
        sa.Column("sd", sa.BigInteger(), nullable=False),
        sa.Column("won", sa.Integer(), nullable=False),
        sa.Column("bb", sa.Float(), nullable=False),
        sa.Column("bb_hands", sa.Integer(), nullable=False),
        sa.Column("aggressive", sa.Integer(), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False),
        *(sa.Column(name + suffix, sa.Integer(), nullable=False) for name in _RATIOS for suffix in ("", "_d")),
        *_emote_counts(),
    )
    op.add_column("statprogress", sa.Column("month_pending", sa.Integer(), nullable=False, server_default="0"))
    op.execute(sa.text("UPDATE statprogress SET month_pending = through WHERE id = 1"))
    op.create_index("ix_walletentry_public_credit_id", "walletentry", ["id"],
                    postgresql_where=sa.text(_CREDIT), sqlite_where=sa.text(_CREDIT))


def downgrade() -> None:
    if op.get_context().as_sql or op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM handparticipantdetail WHERE emotes IS NOT NULL)"
    )):
        raise RuntimeError("Cannot discard collected emote counts. Restore the matching backup.")
    op.drop_index("ix_walletentry_public_credit_id", table_name="walletentry")
    op.drop_table("monthlytotal")
    for table, columns in (
        ("statprogress", ("month_pending",)),
        ("positiontotal", ("emotes", "emote_hands")),
        ("playerhandstat", ("emotes",)),
        ("handparticipantdetail", ("emotes",)),
    ):
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.drop_column(column)
