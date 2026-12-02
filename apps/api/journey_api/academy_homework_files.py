"""Store assignment material and submissions in the same transaction as their homework."""
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from sqlalchemy import CheckConstraint, ForeignKey, LargeBinary, String, delete, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from journey_api.academy_routes import fail, require_staff_entry
from journey_api.account_learning_owner import archived_owner
from journey_api.auth import Actor, get_actor
from journey_api.course_answers import FILE_LIMIT, decode_uploaded_file, download_answer
from journey_api.course_workspace_content import identifier, items, obj
from journey_api.db import Base, get_db


class AcademyHomeworkFile(Base):
    __tablename__ = "academy_homework_files"
    __table_args__ = (CheckConstraint("kind IN ('brief','answer')", name="ck_academy_hw_file_kind"),)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    work_id: Mapped[UUID] = mapped_column(ForeignKey("academy_homeworks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(6))
    name: Mapped[str] = mapped_column(String(240))
    size: Mapped[int]
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


def prepare_homework_files(session, work_id, actor_id, kind, files):
    """Call only after checking edit rights. An existing answer belongs to one learner and work."""
    if kind not in ("brief", "answer"):
        raise ValueError("Unknown homework file kind")
    remaining = FILE_LIMIT
    result = []
    retained = set()
    pending = []
    for value in items(files, 8):
        upload = obj(value)
        if "id" in upload:
            file = session.get(AcademyHomeworkFile, identifier(upload["id"]))
            if (not file or file.work_id != work_id or file.kind != kind
                    or (kind == "answer" and file.user_id != actor_id)):
                fail("附件不属于这份作业或当前提交。", 404)
        else:
            name, content = decode_uploaded_file(upload, remaining)
            file = AcademyHomeworkFile(id=uuid4(), work_id=work_id, user_id=actor_id,
                kind=kind, name=name, size=len(content), content=content)
            pending.append(file)
        if file.id in retained:
            fail("同一个附件只能添加一次。")
        retained.add(file.id)
        remaining -= file.size
        if remaining < 0:
            fail("每份作业或提交的附件合计最多 4 MB。", 413)
        result.append({"id": str(file.id), "name": file.name, "size": file.size})
    if kind == "brief":
        # Changing a draft removes its old attachments and immediately invalidates their download URLs.
        session.execute(delete(AcademyHomeworkFile).where(AcademyHomeworkFile.work_id == work_id,
            AcademyHomeworkFile.kind == "brief", AcademyHomeworkFile.id.not_in(retained)))
    session.add_all(pending)
    return result


def _referenced(content, file_id):
    return any(f.get("id") == str(file_id) for f in content.get("files", []))


def _download(session, actor, file_id, is_staff, head):
    from journey_api.academy_homework_models import AcademyHomeworkSubmission
    from journey_api.academy_homework_routes import learner_work, staff_work

    file = session.get(AcademyHomeworkFile, file_id)
    if not file:
        fail("未找到可访问的作业附件。", 404)
    work = (staff_work(session, actor, file.work_id, review=file.kind == "answer") if is_staff
            else learner_work(session, actor, file.work_id))
    if file.kind == "brief":
        allowed = _referenced(work.content, file_id)
    else:
        if (not is_staff and file.user_id != actor.learner_record_id) or (
                is_staff and session.scalar(select(archived_owner(actor.organization_id, file.user_id)))):
            fail("未找到可访问的作业附件。", 404)
        answer = session.get(AcademyHomeworkSubmission, (work.id, file.user_id))
        allowed = answer and any(_referenced(attempt, file_id)
            for attempt in [answer.content, *answer.content.get("history", [])])
    if not allowed:
        fail("未找到可访问的作业附件。", 404)
    return download_answer(file, head=head, size=file.size)


router = APIRouter()


@router.get("/api/v1/review-admin/homework-files/{file_id}", dependencies=[Depends(require_staff_entry)])
@router.head("/api/v1/review-admin/homework-files/{file_id}", dependencies=[Depends(require_staff_entry)])
def staff_download(file_id: UUID, request: Request, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    return _download(session, actor, file_id, True, request.method == "HEAD")


@router.get("/api/v1/me/homework-files/{file_id}")
@router.head("/api/v1/me/homework-files/{file_id}")
def learner_download(file_id: UUID, request: Request, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    return _download(session, actor, file_id, False, request.method == "HEAD")
