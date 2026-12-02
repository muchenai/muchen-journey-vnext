"""Persist teacher materials and student evidence with their assignment."""
import sqlalchemy as sa
from alembic import op

revision = "0070_academy_homework_files"
down_revision = "0069_academy_homework"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("academy_homework_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("work_id", sa.Uuid(), sa.ForeignKey("academy_homeworks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("kind", sa.String(6), nullable=False),
        sa.Column("name", sa.String(240), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("kind IN ('brief','answer')", name="ck_academy_hw_file_kind"))
    op.create_index("ix_academy_homework_files_work_id", "academy_homework_files", ["work_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM academy_homework_files)")):
        raise RuntimeError("课后作业仍有附件，降级会丢失文件。")
    op.drop_table("academy_homework_files")
