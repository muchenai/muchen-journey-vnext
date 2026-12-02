"""Eligible staff and per-assignment review authority for AI Academy."""
from sqlalchemy import select

from journey_api.academy_routes import fail
from journey_api.config import get_settings
from journey_api.models import Role, RoleAssignment, User, UserStatus
from journey_api.review_admin_models import ReviewAdminAccess


def reviewer_options(session, actor):
    revoked = select(ReviewAdminAccess.user_id).where(
        ReviewAdminAccess.user_id == User.id, ReviewAdminAccess.organization_id == actor.organization_id,
        ReviewAdminAccess.revoked_at.is_not(None)).exists()
    rows = session.execute(select(User.id, User.display_name).join(RoleAssignment, RoleAssignment.user_id == User.id)
        .where(User.organization_id == actor.organization_id, User.status == UserStatus.ACTIVE,
               RoleAssignment.organization_id == actor.organization_id, RoleAssignment.role == Role.REVIEWER,
               User.id.not_in(get_settings().reviewer_excluded_user_ids), ~revoked)
        .order_by(User.display_name, User.id))
    return [{"id": str(uid), "name": name} for uid, name in rows]


def reviewer_fields(options, reviewer_id, *, required=False):
    if reviewer_id is None or reviewer_id == "":
        if required:
            fail("请为每份作业选择审核人。")
        return {}
    for person in options:
        if person["id"] == reviewer_id:
            return {"reviewerId": person["id"], "reviewerName": person["name"]}
    fail("所选审核人不在当前组织的有效审核人员名单中。")


def can_review(actor, rights, reviewer_id, course_author_id):
    if rights["isSuperAdmin"]:
        return True
    if reviewer_id:
        return str(actor.id) == reviewer_id and Role.REVIEWER in actor.roles
    return actor.id == course_author_id
