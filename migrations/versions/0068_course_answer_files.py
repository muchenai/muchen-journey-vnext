"""Keep private uploaded coursework alongside its learner's course edition."""
from alembic import op
import sqlalchemy as sa

revision = "0068_course_answer_files"
down_revision = "0067_course_link_timers"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("course_answer_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(240), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["course_id", "user_id", "revision"],
            ["course_study_records.course_id", "course_study_records.user_id", "course_study_records.revision"],
            ondelete="CASCADE"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM course_answer_files)")):
        raise RuntimeError("课程作业仍有上传文件，降级会丢失提交内容。")
    op.drop_table("course_answer_files")
