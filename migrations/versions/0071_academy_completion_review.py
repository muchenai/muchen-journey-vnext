"""Preserve completion for Academy learners who had finished and already received the series award."""
from datetime import timezone

from alembic import op
import sqlalchemy as sa

revision = "0071_academy_completion_review"
down_revision = "0070_academy_homework_files"
branch_labels = None
depends_on = None


def _finished(course, state):
    for material in course.get("materials", []):
        mid = material["id"]
        if material["kind"] == "video":
            if not state.get("watches", {}).get(mid, {}).get("completed"):
                return False
        elif mid not in state.get("opened", []):
            return False
    for chapter in course.get("chapters", []):
        row = state.get("chapters", {}).get(chapter["id"], {})
        tasks = chapter.get("assessments", [{"id": k} for k in ("exam", "homework") if chapter.get(k)])
        for task in tasks:
            tid = task["id"]
            answer = row.get("assessments", {}).get(tid) or (row.get(tid) if tid in ("exam", "homework") else None)
            if not answer or answer.get("status", "passed") != "passed":
                return False
    return True


def upgrade():
    db = op.get_bind()
    rows = db.execute(sa.text("""
        SELECT r.course_id, r.user_id, r.revision, r.state, coalesce(c.live, c.draft) AS edition,
               a.xp, a.created_at
        FROM course_study_records r
        JOIN workspace_courses c ON c.id = r.course_id AND c.scope = 'academy'
        JOIN course_study_awards a ON a.course_id = c.id AND a.user_id = r.user_id
             AND a.organization_id = c.organization_id AND a.award_key = 'series-completion'
    """)).mappings()
    update = sa.text("""UPDATE course_study_records SET state = :state
                        WHERE course_id = :course AND user_id = :learner AND revision = :rev""").bindparams(
                            sa.bindparam("state", type_=sa.JSON))
    for row in rows:
        course, state = row["edition"], row["state"]
        if state.get("completionReview") or not course or row["revision"] != course.get("learningRevision") or not _finished(course, state):
            continue
        receipt = dict(legacy=True, reviewedAt=row["created_at"].astimezone(timezone.utc).isoformat(),
                       rewardXp=row["xp"], awardedXp=row["xp"])
        db.execute(update, dict(course=row["course_id"], learner=row["user_id"], rev=row["revision"],
                                state={**state, "completionReview":receipt}))


def downgrade():
    # Only remove markers introduced by the backfill. Award ledger entries remain authoritative.
    op.execute("""UPDATE course_study_records SET state = (state::jsonb - 'completionReview')::json
                  WHERE state->'completionReview'->>'legacy' = 'true'""")
