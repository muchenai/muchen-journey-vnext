"""Keep the source of submission-based exploration completion on its immutable version."""
import sqlalchemy as sa
from alembic import op

revision = "0065_submit_completion_source"
down_revision = "0064_profile_mall_points"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("submission_versions", sa.Column("completion_source", sa.String(16), nullable=True))
    op.create_check_constraint("ck_submission_versions_completion_source", "submission_versions",
                               "completion_source = 'SUBMISSION'")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM submission_versions WHERE completion_source IS NOT NULL)")):
        raise RuntimeError("Cannot remove recorded submission completion sources.")
    op.drop_constraint("ck_submission_versions_completion_source", "submission_versions", type_="check")
    op.drop_column("submission_versions", "completion_source")
