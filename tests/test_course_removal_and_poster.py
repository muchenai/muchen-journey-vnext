import base64

import pytest
from sqlalchemy import select

from journey_api.db import SessionLocal
from journey_api.models import AuditEntry
from test_academy import academy, new_course, published, write
from test_academy import ME as LEGACY_ME, OPS as LEGACY_OPS
from test_course_workspace import ME, OPS, data, draft, people


@pytest.mark.parametrize("camp", ["village", "academy"])
def test_published_course_can_be_deleted_without_reopening_or_republishing(people, camp):
    owner, other, learner, _ = people
    params = {"camp": camp}
    course = data(owner.post(OPS, params=params, json={
        "action": "saveCourse", "intent": "publish", "course": draft(reviewer=owner),
    }))["courses"][0]
    command = {"action": "deleteCourse", "id": course["id"], "revision": course["revision"]}
    assert other.post(OPS, params=params, json=command).status_code == 403
    assert owner.post(OPS, params=params, json={**command, "revision": 0}).status_code == 409
    assert not data(owner.post(OPS, params=params, json=command))["courses"]
    assert course["id"] not in {item["id"] for item in data(learner.get(ME, params=params))["courses"]}
    assert owner.post(OPS, params=params, json=command).status_code == 404
    assert owner.post(OPS, params=params, json={"action": "saveCourse", "intent": "publish",
        "course": {**draft(), "id": course["id"], "revision": course["revision"]}}).status_code == 404
    with SessionLocal() as session:
        assert session.scalar(select(AuditEntry.id).where(AuditEntry.resource_id == course["id"],
            AuditEntry.action == "course.workspace.deleteCourse"))


def test_legacy_custom_cover_and_removal(academy):
    staff, learner = academy
    # The cover route must return the uploaded bytes under the learner's own credentials.
    jpeg = b'\xff\xd8\xff\xe0cover-fixture\xff\xd9'
    poster = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    course = new_course(staff, poster=poster)
    path = LEGACY_OPS + '/courses/' + course['id']
    learner_path = LEGACY_ME + '/courses/' + course['id']
    assert learner[0].get(learner_path + '/cover').content == jpeg
    assert 'customPoster' not in course and course['coverUrl']
    assert write(staff, 'patch', path, {"expected_revision": course['revision'],
                 "poster": "https://example.com/invalid"}).status_code == 422
    assert write(staff, 'post', path + '/delete', {"expected_revision": course['revision']}).is_success
    assert not any(c['id'] == course['id'] for c in published(learner))
    assert learner[0].get(learner_path + '/cover').status_code == 404
    assert write(staff, 'post', path + '/visibility',
                 {"expected_revision": course['revision'] + 1, "visible": True}).status_code == 404
