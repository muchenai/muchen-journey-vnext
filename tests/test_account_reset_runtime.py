"""Exercise real reset endpoints using the deployed database table permissions."""
from datetime import UTC, datetime
from pathlib import Path
import runpy
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from journey_api.account_reset_progress import SECTION_KEYS
from journey_api.auth import inherited_learner_ids
from journey_api.academy_homework_files import AcademyHomeworkFile
from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkSubmission
from journey_api.course_workspace_models import CourseAnswerFile, CourseStudyRecord, CourseLinkTimer, CourseStudyPreference
from journey_api.db import SessionLocal, engine, get_db
from journey_api.main import app
from journey_api.models import User, RoleAssignment
from test_course_workspace import people, data
from test_course_completion_reviews import publish_course

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def production_reset_role():
    with engine.begin() as conn:
        if not conn.scalar(text("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname='journey_next_runtime')")):
            conn.execute(text('CREATE ROLE journey_next_runtime'))
        conn.execute(text('GRANT USAGE ON SCHEMA public TO journey_next_runtime'))
        conn.execute(text('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO journey_next_runtime'))
        conn.execute(text('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO journey_next_runtime'))
        grants = runpy.run_path(str(ROOT / 'deploy/course-workspace-release/grant_runtime.py'))
        grants['grant_homework_access'](conn)
        for table in ('mall_point_exchanges', 'mall_exchange_deliveries'):
            conn.execute(text(f'REVOKE ALL ON TABLE {table} FROM journey_next_runtime'))
            conn.execute(text(f'GRANT SELECT ON TABLE {table} TO journey_next_runtime'))
        points = runpy.run_path(str(ROOT / 'deploy/feishu-points-release/grant_runtime.py'))
        points['configure'](conn, True)

    def runtime_db():
        with SessionLocal() as session:
            session.execute(text('SET LOCAL ROLE journey_next_runtime'))
            yield session
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = runtime_db
    try:
        yield
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous


@pytest.mark.parametrize('sections', [['courses'], ['link_time'], ['courses', 'link_time'], list(SECTION_KEYS), ['rewards']])
def test_reset_under_production_permissions_preserves_unselected_records_and_files(people, production_reset_role, sections):
    owner, _, student, uid = people
    course = publish_course(owner)
    cid, wid, file_id, hw_file_id, timer_id = UUID(course['id']), uuid4(), uuid4(), uuid4(), uuid4()
    with SessionLocal.begin() as db:
        org = db.get(User, uid).organization_id
        staff_id = db.scalar(select(User.id).where(User.organization_id == org, User.display_name == '负责人'))
        original_roles = list(db.scalars(select(RoleAssignment.role).where(RoleAssignment.user_id == uid)))
        db.add(CourseStudyRecord(course_id=cid, user_id=uid, revision=course['learningRevision'], state={'chapters':{}, 'marker':'preserved'}))
        db.add(CourseStudyPreference(course_id=cid, user_id=uid, saved=True))
        db.add(AcademyHomework(id=wid, organization_id=org, course_id=cid, author_id=staff_id, revision=1, status='published', content={}))
        db.flush()
        db.add(CourseAnswerFile(id=file_id, course_id=cid, user_id=uid, revision=course['learningRevision'], name='answer.txt', content=b'course evidence'))
        db.add(AcademyHomeworkSubmission(work_id=wid, user_id=uid, revision=1, status='submitted', content={'text':'original answer'}))
        db.add(AcademyHomeworkFile(id=hw_file_id, work_id=wid, user_id=uid, kind='answer', name='answer.txt', size=8, content=b'evidence'))
        db.add(CourseLinkTimer(id=timer_id, organization_id=org, user_id=uid, scope='academy', course_id=cid, revision=course['learningRevision'],
            material_id='m1', started_at=datetime.now(UTC), last_seen_at=datetime.now(UTC), elapsed_ms=15000, active=True))
    path = f'/api/v1/review-admin/account-reset/accounts/{uid}'
    preview = data(owner.get(path+'/preview'))
    before = {s['key']:s['count'] for s in preview['sections']}
    payload = {'confirmedAccountId':str(uid), 'previewToken':preview['previewToken'], 'sections':sections}
    key = str(uuid4())
    with TestClient(app, base_url=str(owner.base_url), raise_server_exceptions=False) as client:
        client.cookies.update(owner.cookies)
        client.headers.update(owner.headers)
        response = client.post(path+'/reset', headers={'Idempotency-Key':key}, json=payload)
        assert data(response)['reset'] is True
        assert data(client.post(path+'/reset', headers={'Idempotency-Key':key}, json=payload))['idempotency_replay']
    after = {s['key']:s['count'] for s in data(owner.get(path+'/preview'))['sections']}
    for section in ('courses', 'link_time'):
        assert after[section] == (0 if section in sections else before[section])
    with SessionLocal() as db:
        current = inherited_learner_ids(db, org, [uid]).get(uid, uid)
        assert list(db.scalars(select(RoleAssignment.role).where(RoleAssignment.user_id == uid))) == original_roles
        if 'courses' not in sections:
            assert db.get(CourseStudyRecord, (cid, current, course['learningRevision'])).state['marker'] == 'preserved'
            assert db.get(CourseAnswerFile, file_id).content == b'course evidence'
            assert db.get(CourseAnswerFile, file_id).user_id == current
            assert db.get(AcademyHomeworkFile, hw_file_id).content == b'evidence'
            assert db.get(AcademyHomeworkFile, hw_file_id).user_id == current
            assert db.get(AcademyHomeworkSubmission, (wid, current)).content['text'] == 'original answer'
        else:
            assert db.get(CourseStudyRecord, (cid, current, course['learningRevision'])) is None
            assert db.get(AcademyHomeworkSubmission, (wid, current)) is None
        if 'link_time' not in sections:
            assert db.get(CourseLinkTimer, timer_id).user_id == current
            assert db.get(CourseLinkTimer, timer_id).elapsed_ms == 15000
        for table in ('course_link_timers', 'academy_homework_submissions', 'mall_point_exchanges'):
            assert not db.scalar(text('SELECT has_table_privilege(:role,:table,\'DELETE\')'), {'role':'journey_next_runtime','table':table})
