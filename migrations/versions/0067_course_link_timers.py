"""Record external study time for workspace and legacy Academy courses."""
from alembic import op
import sqlalchemy as sa

revision = "0067_course_link_timers"
down_revision = "0066_account_learning_round"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("course_link_timers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("scope", sa.String(12), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("material_id", sa.String(120), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("elapsed_ms", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False))
    op.create_index("ix_course_link_timer_report", "course_link_timers", ["organization_id","scope","course_id","user_id","revision"])
    op.create_index("ix_course_link_timer_active", "course_link_timers", ["user_id","active"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM course_link_timers)")):
        raise RuntimeError("Preserve existing external course study time before downgrade.")
    op.drop_table("course_link_timers")
