"""Course-independent assignment editions and recipient-bound learning records."""
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from journey_api.db import Base


class AcademyHomeworkNotification(Base):
    __tablename__ = "academy_homework_notifications"
    __table_args__ = (Index("ix_academy_homework_notification_inbox", "organization_id", "learner_id", "read_at", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(240))
    event_type: Mapped[str] = mapped_column(String(16))
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AcademyHomework(Base):
    __tablename__ = "academy_homeworks"
    __table_args__ = (Index("ix_academy_homework_org_course", "organization_id", "course_id"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspace_courses.id"))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    content: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AcademyHomeworkRecipient(Base):
    """The delivery address remains the corporate account across learning resets."""
    __tablename__ = "academy_homework_recipients"
    __table_args__ = (Index("ix_academy_homework_inbox", "user_id", "work_id"),)
    work_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academy_homeworks.id"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)


class AcademyHomeworkSubmission(Base):
    """The answer and credit follow the active learning round of the recipient."""
    __tablename__ = "academy_homework_submissions"
    work_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academy_homeworks.id"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    content: Mapped[dict] = mapped_column(JSON)
