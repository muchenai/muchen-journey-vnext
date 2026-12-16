"""Staff assignment publishing and the learner's personal AI Academy inbox."""
from collections import defaultdict

from fastapi import APIRouter, Depends, Request
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient, AcademyHomeworkSubmission
from journey_api.academy_progress import duration_exempt, manual_statuses
from journey_api.academy_routes import audit, fail, now, require_staff_entry
from journey_api.account_learning_owner import lock_learning_round
from journey_api.auth import Actor, TEMPORARY_IDENTITY_PROVIDERS, get_actor, inherited_learner_ids, require_company_learner, require_role
from journey_api.course_workspace_content import assignment_type, identifier, integer, items, obj, safe_url, text
from journey_api.course_workspace_models import CourseStudyRecord, WorkspaceCourse
from journey_api.course_workspace_routes import learner_directory, lookup
from journey_api.db import get_db
from journey_api.idempotency import find_replay, store_result
from journey_api.homework_reviewers import can_review, reviewer_fields, reviewer_options
from journey_api.management_access import course_scope
from journey_api.models import AuditEntry, ExternalIdentity, Role, User
from journey_api.review_admin_routes import envelope

router = APIRouter()
staff = APIRouter(prefix="/api/v1/ops/academy-homework", dependencies=[Depends(require_staff_entry)])
learner = APIRouter(prefix="/api/v1/me/academy-homework")


def eligible_people(session, actor):
    active_identity = select(ExternalIdentity.id).where(
        ExternalIdentity.organization_id == actor.organization_id, ExternalIdentity.user_id == User.id,
        ExternalIdentity.revoked_at.is_(None))
    temporary = active_identity.where(ExternalIdentity.provider.in_((*TEMPORARY_IDENTITY_PROVIDERS, "NICKNAME_PHONE"))).exists()
    corporate = active_identity.where(ExternalIdentity.provider == "FEISHU").exists()
    return session.scalars(learner_directory(actor).where(~temporary | corporate)).unique().all()


def staff_query(actor, rights, *, review=False):
    query = select(AcademyHomework).join(WorkspaceCourse).where(
        AcademyHomework.organization_id == actor.organization_id, WorkspaceCourse.organization_id == actor.organization_id,
        WorkspaceCourse.scope == "academy")
    if not rights["isSuperAdmin"]:
        reviewer_id = AcademyHomework.content["reviewerId"].as_string()
        author = WorkspaceCourse.author_id == actor.id
        delegated = and_(Role.REVIEWER in actor.roles, reviewer_id == str(actor.id), AcademyHomework.status == "published")
        query = query.where(or_(and_(author, reviewer_id.is_(None)) if review else author, delegated))
    return query


def staff_work(session, actor, work_id, *, lock=False, review=False):
    query = staff_query(actor, course_scope(session, actor), review=review).where(AcademyHomework.id == identifier(work_id))
    row = session.scalar(query.with_for_update(of=AcademyHomework) if lock else query)
    if not row:
        fail("作业不存在或无管理权限。", 404)
    return row


def inbox_query(actor):
    require_role(actor, Role.LEARNER)
    require_company_learner(actor)
    if actor.entry_role != Role.LEARNER:
        fail("请从学员端登录。", 403)
    return select(AcademyHomework).join(WorkspaceCourse).join(AcademyHomeworkRecipient).where(
        AcademyHomeworkRecipient.user_id == actor.id, AcademyHomework.status == "published",
        AcademyHomework.organization_id == actor.organization_id, WorkspaceCourse.organization_id == actor.organization_id,
        WorkspaceCourse.scope == "academy", WorkspaceCourse.live.is_not(None))


def learner_work(session, actor, work_id, *, lock=False):
    query = inbox_query(actor).where(AcademyHomework.id == identifier(work_id))
    row = session.scalar(query.with_for_update(of=AcademyHomework) if lock else query)
    if not row:
        fail("这份作业未布置给当前账号，或课程已下架。", 404)
    return row


def work_view(work):
    content = {k: v for k, v in work.content.items() if k not in ("learnerIds", "publishedBy")}
    return dict(content, id=str(work.id), courseId=str(work.course_id), revision=work.revision, status=work.status,
                reviewMode="manual", type=content.get("type", "assignment"))


def submission_view(submission):
    if submission:
        return dict(submission.content, revision=submission.revision, status="passed" if submission.status == "awaiting_xp" else submission.status)
    return None


def inbox(session, actor):
    works = session.scalars(inbox_query(actor).order_by(AcademyHomework.updated_at.desc(), AcademyHomework.id)).all()
    submissions = {s.work_id: s for s in session.scalars(select(AcademyHomeworkSubmission).where(
        AcademyHomeworkSubmission.work_id.in_([w.id for w in works]), AcademyHomeworkSubmission.user_id == actor.learner_record_id))}
    choices = {}
    if works:
        for record, live in session.execute(select(CourseStudyRecord, WorkspaceCourse.live)
                .join(WorkspaceCourse, WorkspaceCourse.id == CourseStudyRecord.course_id).where(
                    CourseStudyRecord.course_id.in_({w.course_id for w in works}),
                    CourseStudyRecord.user_id == actor.learner_record_id,
                    WorkspaceCourse.organization_id == actor.organization_id, WorkspaceCourse.scope == "academy")):
            if live and record.revision == live["learningRevision"]:
                choices[record.course_id] = manual_statuses(record.state)
    result = []
    for work in works:
        item = dict(work_view(work), submission=submission_view(submissions.get(work.id)))
        manual = choices.get(work.course_id, {}).get(f"homework:{work.id}")
        if manual:
            item["manualStatus"] = manual
        result.append(item)
    return {"works": result}


def publisher_fields(session, organization_id, courses, works):
    work_authors = {w.id: identifier(w.content["publishedBy"]) if w.content.get("publishedBy") else w.author_id
                    for w, _ in works}
    # Previously the work stored only its draft creator. For a published draft,
    # its last successful save is the publication, even if another teacher sent it.
    legacy = [w.id for w, _ in works if w.status == "published" and w.revision > 1 and not w.content.get("publishedBy")]
    if legacy:
        latest = select(AuditEntry.resource_id, AuditEntry.actor_id).where(
            AuditEntry.organization_id == organization_id, AuditEntry.resource_type == "academy",
            AuditEntry.action == "academy.homework.save", AuditEntry.result == "SUCCESS",
            AuditEntry.resource_id.in_(legacy), AuditEntry.actor_id.is_not(None),
        ).distinct(AuditEntry.resource_id).order_by(AuditEntry.resource_id, AuditEntry.occurred_at.desc(), AuditEntry.id.desc())
        work_authors.update(session.execute(latest).all())
    author_ids = {c.author_id for c in courses} | set(work_authors.values())
    authors = {uid: dict(publisherId=str(uid), publisherName=name) for uid, name in session.execute(
        select(User.id, User.display_name).where(User.organization_id == organization_id, User.id.in_(author_ids)))}
    return ({str(c.id): authors.get(c.author_id, {}) for c in courses},
            {wid: authors.get(uid, {}) for wid, uid in work_authors.items()})


def staff_snapshot(session, actor):
    from journey_api.chapter_homework_review import chapter_review_rows

    rights = course_scope(session, actor)
    courses = select(WorkspaceCourse).where(WorkspaceCourse.organization_id == actor.organization_id,
        WorkspaceCourse.scope == "academy", WorkspaceCourse.live.is_not(None))
    organization_courses = session.scalars(courses.order_by(WorkspaceCourse.id)).all()
    visible = [c for c in organization_courses if rights["isSuperAdmin"] or c.author_id == actor.id]
    works = session.execute(staff_query(actor, rights).add_columns(WorkspaceCourse.author_id)
        .order_by(AcademyHomework.updated_at.desc(), AcademyHomework.id)).all()
    course_publishers, work_publishers = publisher_fields(session, actor.organization_id, organization_courses, works)
    work_ids = [work.id for work, _ in works]
    people = eligible_people(session, actor) if organization_courses else []
    deliveries = defaultdict(list)
    for wid, uid, name in session.execute(select(AcademyHomeworkRecipient.work_id, User.id, User.display_name)
            .join(User, User.id == AcademyHomeworkRecipient.user_id)
            .where(AcademyHomeworkRecipient.work_id.in_(work_ids), User.organization_id == actor.organization_id)
            .order_by(User.display_name, User.id)):
        deliveries[wid].append((uid, name))
    members = {uid for group in deliveries.values() for uid, _ in group}
    owners = inherited_learner_ids(session, actor.organization_id, list(members))
    submissions = {(s.work_id, s.user_id): s for s in session.scalars(select(AcademyHomeworkSubmission)
        .where(AcademyHomeworkSubmission.work_id.in_(list(deliveries)),
               AcademyHomeworkSubmission.user_id.in_([owners.get(uid, uid) for uid in members])))}

    def staff_view(work, course_author):
        allowed = can_review(actor, rights, work.content.get("reviewerId"), course_author)
        recipients = []
        for uid, name in deliveries[work.id]:
            sub = submissions.get((work.id, owners.get(uid, uid)))
            recipients.append(dict(id=str(uid), name=name, submission=submission_view(sub) if allowed else None,
                                   **({"submissionStatus": sub.status} if sub else {})))
        return dict(work_view(work), learnerIds=work.content["learnerIds"], canReview=allowed, recipients=recipients,
                    **work_publishers[work.id])
    return {
        "courses": [dict(id=str(c.id), title=c.live["title"], **course_publishers[str(c.id)],
                         chapters=[{"id": ch["id"], "title": ch["title"]} for ch in c.live.get("chapters", [])])
                    for c in visible],
        "learners": [{"id": str(p.id), "name": p.display_name} for p in people] if visible else [],
        "reviewers": reviewer_options(session, actor),
        "canPublish": rights["canPublish"],
        "chapterReviews": [dict(row, **course_publishers[row["courseId"]])
                           for row in chapter_review_rows(session, actor, rights, organization_courses, people)],
        "works": [staff_view(work, author) for work, author in works],
    }


@staff.get("")
def staff_list(request: Request, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    return envelope(request, staff_snapshot(session, actor))


@learner.get("")
def learner_list(request: Request, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    return envelope(request, inbox(session, actor))


def check_revision(expected, actual):
    if type(expected) is not int or expected != actual:
        fail("这条作业记录已有更新，请刷新后重试。", 409)


def clean_links(raw):
    return list(dict.fromkeys(safe_url(value) for value in items(raw, 8)))


def save_work(session, actor, body, rights, wid):
    from journey_api.academy_homework_files import prepare_homework_files
    raw = obj(body.get("work"))
    course = lookup(session, actor, "academy", raw.get("courseId"), live=True, lock=True)
    if not rights["isSuperAdmin"] and course.author_id != actor.id:
        fail("只能给自己负责的课程布置作业。", 403)
    work = session.get(AcademyHomework, wid)
    if work:
        staff_work(session, actor, wid, lock=True)
        if work.status != "draft":
            fail("该作业已经发布。", 409)
    check_revision(raw.get("revision"), work.revision if work else 0)
    if body.get("intent") not in ("draft", "publish"):
        fail("请选择保存草稿或布置作业。")
    publishing = body["intent"] == "publish"
    selected_reviewer = raw.get("reviewerId", work.content.get("reviewerId") if work else None)
    reviewer = reviewer_fields(reviewer_options(session, actor), selected_reviewer, required=publishing)
    title, prompt = text(raw.get("title"), 150, True), text(raw.get("text"), 8000)
    from journey_api.academy_results import ensure_unique_bindings
    links, xp = clean_links(raw.get("links", [])), 0
    raw_titles = raw.get("linkTitles") or {}
    if not isinstance(raw_titles, dict):
        fail("链接名称格式无效。")
    link_titles = {url: title_val for url in links if (title_val := text(raw_titles.get(url), 240))}
    raw_kinds = raw.get("linkKinds") or {}
    if not isinstance(raw_kinds, dict):
        fail("链接类型格式无效。")
    link_kinds = {url: raw_kinds[url] for url in links if raw_kinds.get(url) in ("link", "form", "document")}
    if publishing:
        ensure_unique_bindings(session, actor.organization_id, course.id, course.live, work_id=wid,
                               work=dict(links=links, linkTitles=link_titles, linkKinds=link_kinds))
    kind = assignment_type(raw.get("type", work.content.get("type", "assignment") if work else "assignment"))
    scope = raw.get("scope")
    if scope not in ("all", "selected"):
        fail("请选择接收范围。")
    chapter_id = text(raw.get("chapterId"), 100)
    chapter = next((c for c in course.live["chapters"] if c["id"] == chapter_id), None)
    if chapter_id and not chapter:
        fail("所选章节已更新，请重新选择。", 409)
    people = {p.id for p in eligible_people(session, actor)}
    selected = set(identifier(uid) for uid in items(raw.get("learnerIds", []), 10000)) if scope == "selected" else set()
    if not selected <= people:
        fail("接收名单包含不可访问这门课程的学员。")
    targets = selected if scope == "selected" else people
    if publishing and not targets:
        fail("请至少选择一位可接收作业的学员。")
    if work is None:
        work = AcademyHomework(id=wid, organization_id=actor.organization_id, course_id=course.id, author_id=actor.id,
            revision=0, status="draft", content={})
        session.add(work)
        session.flush()
    files = prepare_homework_files(session, wid, actor.id, "brief", raw.get("files", []))
    if publishing and not any((prompt, links, files)):
        fail("请填写作业要求、添加附件或粘贴云端链接。")
    work.course_id = course.id
    work.content = dict(title=title, text=prompt, links=links, files=files, xp=xp, reviewMode="manual", type=kind, scope=scope,
                        learnerIds=sorted(map(str, selected)), courseTitle=course.live["title"],
                        chapterId=chapter_id or None, chapterTitle=chapter["title"] if chapter else "",
                        **({"linkTitles": link_titles} if link_titles else {}),
                        **({"linkKinds": link_kinds} if link_kinds else {}), **reviewer)
    work.revision += 1
    work.updated_at = now()
    if publishing:
        work.status = "published"
        work.content["publishedBy"] = str(actor.id)
        session.add_all(AcademyHomeworkRecipient(work_id=wid, user_id=u) for u in targets)


def review_submission(session, actor, body, work, principal, owner):
    from journey_api.academy_homework_notifications import notify_independent
    if not session.get(AcademyHomeworkRecipient, (work.id, principal)):
        fail("这位学员不在作业接收名单内。", 404)
    sub = session.get(AcademyHomeworkSubmission, (work.id, owner))
    xp_review = body["action"] == "award"
    if xp_review:
        fail("作业经验已统一由课程完成审核发放，请刷新页面。", 409)
    if not sub or sub.status != "submitted":
        fail("没有等待作业审核的提交。", 409)
    check_revision(body.get("revision"), sub.revision)
    decision = body.get("decision")
    if decision not in ("pass", "return"):
        fail("请选择通过或退回修改。")
    feedback = text(body.get("feedback"), 4000, decision == "return")
    sub.status = "returned" if decision == "return" else "passed"
    sub.content = dict(sub.content, feedback=feedback, reviewedAt=now().isoformat(),
                       reviewedBy=str(actor.id), awardedXp=0)
    sub.revision += 1
    event_type = "XP_APPROVED" if xp_review else "RETURNED" if sub.status == "returned" else "APPROVED"
    notify_independent(session, work, owner, sub, event_type)


def replay_args(actor_id, key, action, body):
    return dict(actor_id=actor_id, command="academy.homework." + action, key=key, payload=body)


@staff.post("")
def staff_mutate(request: Request, body: dict, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    rights = course_scope(session, actor, lock=True)
    action = body.get("action")
    if action in ("gradeChapter", "awardChapter"):
        from journey_api.chapter_homework_review import review_chapter
        review_chapter(session, request, actor, rights, body)
        return envelope(request, staff_snapshot(session, actor))
    if action == "save":
        raw = obj(body.get("work"))
        wid, revision = identifier(raw.get("id")), integer(raw.get("revision"))
        key = f"{wid}/{revision}"
    elif action in ("grade", "award"):
        wid, principal = identifier(body.get("id")), identifier(body.get("learnerId"))
        lock_learning_round(session, principal)
        work = staff_work(session, actor, wid, lock=True, review=True)
        owner = inherited_learner_ids(session, actor.organization_id, [principal]).get(principal, principal)
        key = f"{wid}/{owner}/{integer(body.get('revision'))}"
    else:
        fail("作业操作无效。")
    replay = replay_args(actor.id, key, action, body)
    if not find_replay(session, **replay):
        if action == "save":
            save_work(session, actor, body, rights, wid)
        else:
            review_submission(session, actor, body, work, principal, owner)
        audit(session, request, actor, "academy.homework." + action, wid)
        store_result(session, **replay, response={"id": str(wid)})
        session.commit()
    return envelope(request, staff_snapshot(session, actor))


@learner.post("")
def submit(request: Request, body: dict, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    from journey_api.academy_homework_files import prepare_homework_files
    from journey_api.academy_homework_notifications import notify_independent
    if body.get("action") != "submit":
        fail("作业提交操作无效。")
    work = learner_work(session, actor, body.get("id"), lock=True)
    owner = actor.learner_record_id
    course = session.get(WorkspaceCourse, work.course_id)
    if course and course.live:
        from journey_api.course_learning import chapter_elapsed_seconds, merged_link_seconds
        from journey_api.course_link_time import link_totals
        target_ch_id = work.content.get("chapterId")
        gated_chapters = [
            ch for ch in course.live.get("chapters", ())
            if (not target_ch_id or ch.get("id") == target_ch_id) and int(ch.get("requiredSeconds") or 0) > 0
        ]
        if gated_chapters:
            from journey_api.course_workspace_models import CourseStudyAward

            rev = course.live["learningRevision"]
            rec = session.get(CourseStudyRecord, (course.id, owner, rev))
            st = rec.state if rec and isinstance(rec.state, dict) else {}
            settled_award = session.scalar(
                select(CourseStudyAward.id).where(
                    CourseStudyAward.course_id == course.id,
                    CourseStudyAward.user_id == owner,
                    CourseStudyAward.award_key == "series-completion",
                )
            )
            if not duration_exempt(st, settled_award):
                ch_states = st.get("chapters") or {}
                times = link_totals(session, actor.organization_id, "academy", [course.id], [owner]).get((course.id, owner, rev))
                link_sec = merged_link_seconds(st, times)
                watches = st.get("watches", {})
                for ch in gated_chapters:
                    if ((ch_states.get(ch["id"]) or {}).get("durationSatisfied")
                            or manual_statuses(st).get("duration:" + ch["id"]) == "completed"):
                        continue
                    if chapter_elapsed_seconds(ch, watches, link_sec) < int(ch["requiredSeconds"]):
                        fail("请先达到课程要求的学习时长，再提交作业。", 409)
    revision = integer(body.get("revision"))
    replay = replay_args(owner, f"{work.id}/{revision}", "submit", body)
    if not find_replay(session, **replay):
        sub = session.get(AcademyHomeworkSubmission, (work.id, owner))
        check_revision(revision, sub.revision if sub else 0)
        if sub and sub.status != "returned":
            fail("这份作业已经提交。", 409)
        answer = text(body.get("text"), 8000)
        links = clean_links(body.get("links", []))
        files = prepare_homework_files(session, work.id, owner, "answer", body.get("files", []))
        if not any((answer, links, files)):
            fail("请填写答案、添加附件或粘贴云端链接。")
        history = []
        if sub:
            history = [*sub.content.get("history", []), {k:v for k,v in sub.content.items() if k != "history"}]
        else:
            sub = AcademyHomeworkSubmission(work_id=work.id, user_id=owner)
        sub.content = dict(text=answer, links=links, files=files, feedback="", history=history,
            submittedAt=now().isoformat(), awardedXp=0)
        sub.status = "submitted"
        sub.revision = revision + 1
        session.add(sub)
        notify_independent(session, work, owner, sub, "SUBMITTED")
        audit(session, request, actor, "academy.homework.submit", work.id)
        store_result(session, **replay, response={"id": str(work.id)})
        session.commit()
    return envelope(request, inbox(session, actor))


router.include_router(staff)
router.include_router(learner)
