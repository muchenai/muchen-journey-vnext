import base64
from uuid import UUID, uuid4

from journey_api.course_answers import FILE_LIMIT
from journey_api.db import SessionLocal
from journey_api.models import Role, User
from test_course_workspace import OPS as COURSES, data, draft, identity, people


STAFF = "/api/v1/ops/academy-homework"
LEARNER = "/api/v1/me/academy-homework"
STAFF_FILE = "/api/v1/review-admin/homework-files/"
LEARNER_FILE = "/api/v1/me/homework-files/"


def as_upload(name, content):
    return {"name": name, "data": base64.b64encode(content).decode("ascii")}


def homework(owner, learners):
    raw = draft()
    raw["chapters"][0]["assessments"] = []
    course = data(owner.post(COURSES, json={"action": "saveCourse", "intent": "publish", "course": raw}))["courses"][0]
    return {"id": str(uuid4()), "revision": 0, "courseId": course["id"], "reviewMode": "manual", "xp": 10,
            "scope": "selected", "learnerIds": [str(uid) for uid in learners], "title": "根据附件完成作业",
            "reviewerId": course["author"]["id"]}


def test_real_homework_files_follow_the_work_and_submission(people):
    staff, other_admin, first, first_id = people
    with SessionLocal() as session:
        org = session.get(User, first_id).organization_id
    peer, peer_id = identity(org, Role.LEARNER, "同班学员")
    outsider, _ = identity(org, Role.LEARNER, "未收到作业的学员")
    content = b"\x00\xfe\xffraw workbook template\x00"
    work = homework(staff, [first_id, peer_id])
    work["files"] = [as_upload("数据模板.custom", content)]
    saved = data(staff.post(STAFF, json={"action":"save", "intent":"draft", "work":work}))["works"][0]
    material = saved["files"][0]
    assert material == {"id": str(UUID(material["id"])), "name": "数据模板.custom", "size": len(content)}
    assert staff.get(STAFF_FILE + material["id"]).content == content
    assert first.get(LEARNER_FILE + material["id"]).status_code == 404
    assert other_admin.get(STAFF_FILE + material["id"]).status_code == 404
    work.update(revision=saved["revision"], files=[{"id":material["id"]}])
    data(staff.post(STAFF, json={"action":"save", "intent":"publish", "work":work}))
    for student in (first, peer):
        response = student.get(LEARNER_FILE + material["id"])
        assert response.content == content
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
        head = student.head(LEARNER_FILE + material["id"])
        assert head.content == b"" and int(head.headers["content-length"]) == len(content)
    assert outsider.get(LEARNER_FILE + material["id"]).status_code == 404
    answer_bytes = b"\x00\x01learner original\xe7"
    result = data(first.post(LEARNER, json={"id":work["id"], "action":"submit", "revision":0,
                       "files":[as_upload("复盘结果.bin", answer_bytes)]}))
    answer_id = result["works"][0]["submission"]["files"][0]["id"]
    assert first.get(LEARNER_FILE + answer_id).content == answer_bytes
    assert staff.get(STAFF_FILE + answer_id).content == answer_bytes
    assert peer.get(LEARNER_FILE + answer_id).status_code == 404
    assert other_admin.get(STAFF_FILE + answer_id).status_code == 404


def test_draft_file_replacement_and_failed_save_are_atomic(people):
    staff, _, _, learner_id = people
    work = homework(staff, [learner_id])
    work["files"] = [as_upload("原稿.txt", b"old")]
    result = data(staff.post(STAFF, json={"action":"save", "intent":"draft", "work":work}))["works"][0]
    original = result["files"][0]["id"]
    work["revision"] = result["revision"]
    for bad_files, code in [
        ([as_upload("../材料", b"123")], 422),
        ([{"name":"附件", "data":"?"}], 422),
        ([{"id":original}, as_upload("大文件", bytes(FILE_LIMIT))], 413),
        ([as_upload(str(i), b"") for i in range(9)], 422),
    ]:
        work["files"] = bad_files
        assert staff.post(STAFF, json={"action":"save", "intent":"draft", "work":work}).status_code == code
        assert staff.get(STAFF_FILE + original).content == b"old"
    work["files"] = [as_upload("定稿.xlsx", b"final")]
    result = data(staff.post(STAFF, json={"action":"save", "intent":"publish", "work":work}))["works"][0]
    assert staff.get(STAFF_FILE + result["files"][0]["id"]).content == b"final"
    assert staff.get(STAFF_FILE + original).status_code == 404
