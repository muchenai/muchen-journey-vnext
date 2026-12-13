"""Resolve account-bound learning rounds without changing authentication identities."""
from hashlib import sha256
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from journey_api.errors import ApiError
from journey_api.models import AccountLearningRound, AuditEntry, CompletionCode


def archived_owner(organization_id, owner_id):
    table = AccountLearningRound
    return select(table.id).where(
        table.organization_id == organization_id,
        or_(table.previous_owner_id == owner_id, table.principal_id == owner_id,
            (table.owner_id == owner_id) & table.ended_at.is_not(None)),
    ).exists() & ~select(table.id).where(
        table.organization_id == organization_id, table.owner_id == owner_id, table.ended_at.is_(None),
    ).exists()


def current_principal(session, organization_id, owner_id):
    return session.scalar(select(AccountLearningRound.principal_id).where(
        AccountLearningRound.organization_id == organization_id, AccountLearningRound.owner_id == owner_id,
        AccountLearningRound.ended_at.is_(None)))


def current_round(session, organization_id, principal_id):
    return session.scalar(select(AccountLearningRound).where(
        AccountLearningRound.organization_id == organization_id,
        AccountLearningRound.principal_id == principal_id, AccountLearningRound.ended_at.is_(None)))


def course_reset_cutoff(session, organization_id, principal_id, section: str = "courses"):
    """Use committed reset receipts, including in-place selective course resets.

    Resetting unrelated sections must not discard still-valid course results.
    Older reset receipts omitted selected_keys because they reset all sections.
    """
    resets = select(AuditEntry.occurred_at).where(
        AuditEntry.organization_id == organization_id,
        AuditEntry.resource_id == principal_id,
        AuditEntry.resource_type == "learner_account",
        AuditEntry.action == "review_admin.account_reset", AuditEntry.result == "SUCCESS",
    )
    cutoff = session.scalar(resets.where(or_(
        AuditEntry.details["selected_keys"].as_string().is_(None),
        AuditEntry.details["selected_keys"].cast(JSONB).contains([section]),
    )).order_by(AuditEntry.occurred_at.desc()).limit(1))
    if cutoff is not None or session.scalar(resets.limit(1)) is not None:
        return cutoff
    # Compatibility with pre-audit learning-round resets.
    round_ = current_round(session, organization_id, principal_id)
    return round_.started_at if round_ else None


def lock_learning_round(session, principal_id, *, exclusive=False, wait=True):
    """Learner requests may run concurrently. Only a round switch needs exclusivity."""
    if session.get_bind().dialect.name != "postgresql":
        return
    key = int.from_bytes(sha256(f"learning-round:{principal_id}".encode()).digest()[:8], "big", signed=True)
    if exclusive:
        granted = session.scalar(select(func.pg_try_advisory_xact_lock(key)))
    elif wait:
        session.execute(select(func.pg_advisory_xact_lock_shared(key)))
        return
    else:
        granted = session.scalar(select(func.pg_try_advisory_xact_lock_shared(key)))
    if not granted:
        raise ApiError(409, "ACCOUNT_BUSY", "学员正在操作或档案正在切换，请稍后重新预览。")


def learning_owner_history(session, organization_id, owner_id):
    """Find one login's former round owners, including its retired phone account."""
    principal = current_principal(session, organization_id, owner_id)
    if principal is None:
        return {owner_id}
    migrated = set(session.scalars(select(CompletionCode.user_id).where(
        CompletionCode.organization_id == organization_id, CompletionCode.migrated_to_user_id == principal,
        CompletionCode.used_at.is_not(None))))
    principals = {principal} | migrated
    if migrated:
        principals.update(session.scalars(select(AccountLearningRound.principal_id).where(
            AccountLearningRound.organization_id == organization_id, AccountLearningRound.owner_id.in_(migrated))))
    owners = principals.copy()
    for previous, active in session.execute(select(AccountLearningRound.previous_owner_id, AccountLearningRound.owner_id)
            .where(AccountLearningRound.organization_id == organization_id,
                   AccountLearningRound.principal_id.in_(principals))):
        owners.update((previous, active))
    return owners
