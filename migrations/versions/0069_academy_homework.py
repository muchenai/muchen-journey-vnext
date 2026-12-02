"""Publish independent post-course assignments and deliver them to learner accounts."""
from alembic import op
import sqlalchemy as sa

revision = "0069_academy_homework"
down_revision = "0068_course_answer_files"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("academy_homeworks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("course_id", sa.Uuid(), sa.ForeignKey("workspace_courses.id"), nullable=False),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_academy_homework_org_course", "academy_homeworks", ["organization_id", "course_id"])
    op.create_table("academy_homework_recipients",
        sa.Column("work_id", sa.Uuid(), sa.ForeignKey("academy_homeworks.id"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True))
    op.create_index("ix_academy_homework_inbox", "academy_homework_recipients", ["user_id", "work_id"])
    op.create_table("academy_homework_submissions",
        sa.Column("work_id", sa.Uuid(), sa.ForeignKey("academy_homeworks.id"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM academy_homeworks)")):
        raise RuntimeError("已有课后作业，降级会删除发布与提交记录。")
    op.drop_table("academy_homework_submissions")
    op.drop_table("academy_homework_recipients")
    op.drop_table("academy_homeworks")
