"""Reset boundaries survive grade refreshes without blocking new form attempts."""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from journey_api.academy_routes import now
from journey_api.account_reset_progress import SECTION_KEYS
from journey_api.db import SessionLocal
from journey_api.models import Role, User
from test_account_reset_runtime import production_reset_role
from journey_api.academy_results import ingest
from test_academy_results import configure, form_links, source
from test_academy_homework import STAFF, work_for
from test_course_workspace import people, data, graduation_link, identity
from test_course_completion_reviews import publish_course


def sync(settings, *records):
    with SessionLocal() as db:
        db.execute(text('SET LOCAL ROLE journey_next_runtime'))
        return ingest(db, settings, list(records))


@pytest.mark.parametrize('independent', [False, True])
@pytest.mark.parametrize('sections,migrated', [
    (['courses'], False), (['courses','link_time'], False), (list(SECTION_KEYS), False),
    (['link_time'], False), (['rewards'], False), (['courses'], True),
])
def test_grade_sync_respects_selected_reset_and_accepts_new_attempts(people, production_reset_role, independent, sections, migrated):
    owner, _, student, uid = people
    if migrated:
        with SessionLocal() as db:
            org = db.get(User, uid).organization_id
        student, corporate_id = identity(org, Role.LEARNER, '迁移后的飞书学员')
        with SessionLocal.begin() as db:
            db.add(graduation_link(db.get(User, uid), corporate_id))
        uid = corporate_id
    settings, open_id = configure(uid)
    quiz = 'reset-' + uuid4().hex
    course = publish_course(owner, tasks=[] if independent else [dict(id='q', prompt='表单', xp=0, **form_links(quiz))])
    if independent:
        work = work_for(course, scope='selected', learnerIds=[str(uid)], **form_links(quiz))
        data(owner.post(STAFF, json=dict(action='save', intent='publish', work=work)))
    old = source(open_id, quiz=quiz, timestamp=int((now()-timedelta(minutes=1)).timestamp()*1000))
    assert sync(settings, old)['updated'] == 1
    path = f'/api/v1/review-admin/account-reset/accounts/{uid}'
    preview = data(owner.get(path+'/preview'))
    assert data(owner.post(path+'/reset', headers={'Idempotency-Key':str(uuid4())}, json={
        'confirmedAccountId':str(uid), 'previewToken':preview['previewToken'], 'sections':sections}))['reset']
    feedback = f"/api/v1/me/academy-results/{course['id']}"
    rows = data(student.get(feedback))['rows']
    if 'courses' in sections:
        assert all(row['submission'] is None for row in rows)
    else:
        assert any(row['submission'] for row in rows)
    # Neither repeated synchronization nor a result correction to the same old
    # attempt may bring a cleared answer back.
    for old_result in (old, source(open_id, quiz=quiz, result='更新后的旧成绩', timestamp=old['fields']['提交时间'])):
        result = sync(settings, old_result)
        if 'courses' in sections:
            assert result['updated'] == 0
            assert all(row['submission'] is None for row in data(student.get(feedback))['rows'])
    fresh = source(open_id, quiz=quiz, timestamp=int((now()+timedelta(seconds=1)).timestamp()*1000), rid='recNewAttempt')
    assert sync(settings, fresh)['updated'] == 1
    row = next(row for row in data(student.get(feedback))['rows'] if row['submission'])
    assert row['submission']['feishuResult']['recordId'] == 'recNewAttempt'
    assert row['submission']['status'] == 'passed'
    assert sync(settings, fresh)['updated'] == 0
