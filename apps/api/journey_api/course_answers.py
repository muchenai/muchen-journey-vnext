"""Submission evidence is committed with the answer and can only be downloaded."""
import base64
import binascii
import re
from uuid import uuid4
from urllib.parse import quote

from fastapi import Response

from journey_api.academy_routes import fail
from journey_api.course_workspace_content import items, obj, safe_url, text
from journey_api.course_workspace_models import CourseAnswerFile

FILE_LIMIT = 4 * 1024 * 1024


def assessment_answer(chapter_state, assessment_id):
    result = chapter_state.get("assessments", {}).get(assessment_id)
    if result is None and assessment_id in ("exam", "homework"):
        return chapter_state.get(assessment_id)
    return result


def assessment_passed(submission):
    # Answers saved before manual review were final, including zero-XP answers.
    return bool(submission) and submission.get("status", "passed") in ("passed", "awaiting_xp")


def put_answer(chapter_state, task_id, answer):
    chapter_state.setdefault("assessments", {})[task_id] = answer
    if task_id in ("exam", "homework"):
        chapter_state[task_id] = answer


def decode_uploaded_file(upload, remaining):
    raw_name = upload.get("name")
    if not isinstance(raw_name, str) or re.search(r"[\\/\x00-\x1f\x7f]", raw_name):
        fail("上传文件名无效。")
    name = text(raw_name, 240, True)
    if name in (".", ".."):
        fail("上传文件名无效。")
    encoded = upload.get("data")
    if not isinstance(encoded, str):
        fail("上传文件内容无效。")
    if len(encoded) > ((remaining + 2) // 3) * 4:
        fail("单次提交的文件合计最多 4 MB。", 413)
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        fail("上传文件内容无效。")
    if len(data) > remaining:
        fail("单次提交的文件合计最多 4 MB。", 413)
    return name, data


def submission_body(session, actor, row, payload, *, previous=None):
    answer = text(payload.get("text"), 8000)
    links = [safe_url(link) for link in items(payload.get("links", []), 8)]
    files = []
    remaining = FILE_LIMIT
    reusable = {f["id"]: f for f in (previous or {}).get("files", [])}
    for raw in items(payload.get("files", []), 8):
        upload = obj(raw)
        if "id" in upload:
            existing = reusable.pop(str(upload["id"]), None)
            if not existing:
                fail("只能保留本题上次提交的附件。")
            remaining -= existing["size"]
            if remaining < 0:
                fail("单次提交的文件合计最多 4 MB。", 413)
            files.append(existing)
            continue
        name, data = decode_uploaded_file(upload, remaining)
        remaining -= len(data)
        uid = uuid4()
        session.add(CourseAnswerFile(id=uid, course_id=row.id, user_id=actor.id,
                    revision=row.live["learningRevision"], name=name, content=data))
        files.append(dict(id=str(uid), name=name, size=len(data), url=f"/api/learner/course-answers/{uid}"))
    if not (answer or links or files):
        fail("请填写答案、添加文档链接或选择文件。")
    return dict(text=answer, links=links, files=files)


def download_answer(file, *, head=False, size=None):
    data = b"" if head and size is not None else file.content
    return Response(content=b"" if head else data, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(file.name, safe=""),
        "Content-Length": str(len(data) if size is None else size),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })
