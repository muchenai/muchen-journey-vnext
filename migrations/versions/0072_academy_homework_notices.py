"""Store learner-scoped in-app Academy homework notifications."""
from alembic import op
import sqlalchemy as sa

revision = "0072_academy_homework_notices"
down_revision = "0071_academy_completion_review"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("academy_homework_notifications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("learner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("event_type", sa.String(16), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_academy_homework_notification_inbox", "academy_homework_notifications",
                    ["organization_id", "learner_id", "read_at", "created_at"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM academy_homework_notifications)")):
        raise RuntimeError("已有学员作业通知，降级会删除通知与已读记录。")
    op.drop_table("academy_homework_notifications")
