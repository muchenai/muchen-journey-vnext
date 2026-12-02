"""Give reset learners a fresh record owner while retaining immutable history."""
from alembic import op
import sqlalchemy as sa

revision = "0066_account_learning_round"
down_revision = "0065_submit_completion_source"
branch_labels = None
depends_on = None


OLD_CHECK = "AND (u.status = 'ACTIVE' OR"
NEW_CHECK = """AND (EXISTS (
        SELECT 1 FROM account_learning_rounds round
        JOIN users principal ON principal.id = round.principal_id AND principal.organization_id = round.organization_id
        JOIN role_assignments role ON role.user_id = principal.id AND role.organization_id = principal.organization_id
        WHERE round.owner_id = u.id AND round.organization_id = a.organization_id AND round.ended_at IS NULL
          AND principal.status = 'ACTIVE' AND role.role = 'LEARNER'
    ) OR u.status = 'ACTIVE' OR"""


def replace_owner_check(existing, replacement):
    sql = op.get_bind().scalar(sa.text(
        "SELECT pg_get_functiondef('enforce_exploration_ai_submission()'::regprocedure)"))
    if not sql or sql.count(existing) != 1:
        raise RuntimeError("Unexpected exploration AI ownership function")
    op.execute(sql.replace(existing, replacement))


def upgrade():
    op.create_table("account_learning_rounds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("principal_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("previous_owner_id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        *(sa.ForeignKeyConstraint([key, "organization_id"], ["users.id", "users.organization_id"])
          for key in ("principal_id", "owner_id", "previous_owner_id")),
        sa.CheckConstraint("owner_id <> principal_id AND owner_id <> previous_owner_id", name="ck_learning_round_owner"))
    for key in ("principal", "owner"):
        op.create_index(f"uq_learning_round_active_{key}", "account_learning_rounds", [key + "_id"],
                        unique=True, postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("ix_learning_round_previous", "account_learning_rounds", ["organization_id", "previous_owner_id"])
    replace_owner_check(OLD_CHECK, NEW_CHECK)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM account_learning_rounds)")):
        raise RuntimeError("Cannot discard account learning rounds that are in use")
    replace_owner_check(NEW_CHECK, OLD_CHECK)
    op.drop_table("account_learning_rounds")
