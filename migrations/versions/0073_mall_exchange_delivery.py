"""Track Feishu delivery and company settlement for new mall point exchanges."""
from alembic import op
import sqlalchemy as sa

revision = "0073_mall_exchange_delivery"
down_revision = "0072_academy_homework_notices"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("mall_exchange_deliveries",
        sa.Column("exchange_id", sa.Uuid(), sa.ForeignKey("mall_point_exchanges.id"), primary_key=True),
        sa.Column("target_hash", sa.String(64), nullable=False),
        sa.Column("open_id", sa.String(180), nullable=False),
        sa.Column("create_started_at", sa.DateTime(timezone=True)),
        sa.Column("record_id", sa.String(128)),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("receipt", sa.String()),
        sa.Column("credited_at", sa.DateTime(timezone=True)),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'credited', 'failed')", name="ck_mall_delivery_status"))
    op.create_index("ix_mall_delivery_due", "mall_exchange_deliveries", ["target_hash", "status", "next_attempt_at"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            DO $$
            BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'journey_next_runtime') THEN
                    REVOKE ALL ON TABLE mall_exchange_deliveries FROM journey_next_runtime;
                    GRANT SELECT ON TABLE mall_exchange_deliveries TO journey_next_runtime;
                END IF;
            END; $$
        """)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM mall_exchange_deliveries)")):
        raise RuntimeError("已有公司积分兑换单，请保留入账状态及经验占用记录。")
    op.drop_table("mall_exchange_deliveries")
