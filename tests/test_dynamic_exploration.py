"""Regression coverage for the authenticated dynamic exploration lifecycle."""
import uuid
import sys
from datetime import UTC, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from journey_api.db import SessionLocal
from journey_api.exploration_models import ExplorationCatalogTask, ExplorationWork
from journey_api.exploration_service import settle_treasures
from journey_api.fixtures import ORGANIZATION_ID
from journey_api.models import Assignment, Review
from test_reviewer_workbench import client_for
from test_wp09_feishu_identity import assert_ok


def post(pair, path, body, key=None):
    return pair[0].post('/api/v1/' + path, json=body,
        headers={'X-CSRF-Token': pair[1], 'Idempotency-Key': key or str(uuid.uuid4())})


@pytest.fixture
def exploration(monkeypatch, request):
    """Each scenario owns its organization and leaves the default queue alone."""
    from journey_api.config import get_settings
    from journey_api.identity import CSRF_COOKIE, SESSION_COOKIE, credential_hash
    from journey_api.models import ExternalIdentity, IdentitySession, Organization, Role, RoleAssignment, User
    from journey_api.review_admin_models import ReviewAdminAccess
    organization_id, author, learner_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(sys.modules[__name__], 'ORGANIZATION_ID', organization_id)
    with SessionLocal.begin() as session:
        session.add(Organization(id=organization_id, name='独立探索营回归测试组织'))
        session.flush()
        session.add_all([User(id=author, organization_id=organization_id, display_name='课程发布人'),
            User(id=learner_id, organization_id=organization_id, display_name='课程学员')])
        session.flush()
        session.add_all([RoleAssignment(id=uuid.uuid4(), organization_id=organization_id, user_id=author, role=Role.REVIEWER),
            RoleAssignment(id=uuid.uuid4(), organization_id=organization_id, user_id=learner_id, role=Role.LEARNER)])
        session.add(ReviewAdminAccess(user_id=author, organization_id=organization_id, access_role='super_admin',
            level='初级', domain='产品开发', granted_by=author))

    def login(user_id, role):
        token, csrf = uuid.uuid4().hex + uuid.uuid4().hex, uuid.uuid4().hex + uuid.uuid4().hex
        with SessionLocal.begin() as session:
            identity = ExternalIdentity(id=uuid.uuid4(), user_id=user_id, organization_id=organization_id,
                provider='FEISHU' if role == Role.REVIEWER else getattr(request, 'param', 'NICKNAME_PHONE'), subject=uuid.uuid4().hex,
                revision=1, verified_at=datetime.now(UTC))
            session.add(identity)
            session.flush()
            session.add(IdentitySession(id=uuid.uuid4(), organization_id=organization_id, user_id=user_id,
                external_identity_id=identity.id, external_identity_revision=1, role=role,
                token_hash=credential_hash(get_settings().session_secret, 'session', token),
                csrf_token_hash=credential_hash(get_settings().session_secret, 'csrf', csrf),
                expires_at=datetime.now(UTC) + timedelta(hours=1)))
        client = client_for('exploration-' + str(user_id))
        client.cookies.set(SESSION_COOKIE, token)
        client.cookies.set(CSRF_COOKIE, csrf)
        return client, csrf

    return login(author, Role.REVIEWER), login(learner_id, Role.LEARNER), author


def publish(exploration, mode='learning', *, legacy_empty_requirements=False, **changes):
    staff, learner, author = exploration
    task_id = str(uuid.uuid4())
    content = dict(title='动态探索营课程', summary='阅读课程材料，了解公司的任务要求和具体学习内容。',
        camp='exploration', order=9999, completionMode=mode, domain='', difficulty='', badges=[],
        materials=[dict(id='link', name='课程材料', type='link', url='https://example.com/learning')],
        reviewMode='manual', passScore=60, rubric=[], rubricAttachments=[])
    content.update(changes)
    if mode == 'assessment' and not content.get('taskFiles') and 'assessmentUrl' not in changes:
        content['assessmentUrl'] = 'https://example.com/test'
    draft = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{task_id}',
        headers={'X-CSRF-Token': staff[1]}, json={'id': task_id, 'expected_revision': 0, 'content': content}))
    if legacy_empty_requirements:
        # Reconstruct a pre-upgrade draft before its immutable first publish.
        from journey_api.models import TaskDefinition
        from journey_api.review_admin_models import ReviewAdminTask
        with SessionLocal.begin() as session:
            session.get(TaskDefinition, uuid.UUID(task_id)).stable_key = 'EXPLORATION-DYNAMIC-20261117-' + task_id
            profile = session.get(ReviewAdminTask, uuid.UUID(task_id))
            profile.content = {**profile.content, 'requirements': []}
    resources = [*content['materials'], *(content.get('taskFiles', []) if mode != 'checkin' else [])]
    links = [item['url'] for item in resources if item['type'] == 'link']
    if (mode == 'assessment' or mode == 'learning' and content.get('taskFiles')) and content.get('assessmentUrl'):
        links.append(content['assessmentUrl'])
    live = assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish', dict(expected_revision=draft['revision'],
        reviewed_by=str(author), verified_material_urls=list(dict.fromkeys(links)))))
    return task_id, live, content


def read(learner, task_id):
    return assert_ok(learner[0].get('/api/v1/me/exploration', params={'command': 'learnerTask', 'taskId': task_id}))


def command(learner, task, name, **values):
    return post(learner, 'me/exploration', dict(command=name, taskId=task['id'],
        versionId=task['versionId'], revision=task['revision'], **values))


def finish_for_unlock(learner, task_id):
    task = read(learner, task_id)
    if task['completionMode'] == 'assessment':
        if not task['claimed']:
            task = assert_ok(command(learner, task, 'claim'))
        return assert_ok(command(learner, task, 'submit', answer='已经完成本课程测试，提交结果供审核。'))
    if task['completionMode'] == 'learning':
        for index in range(len(task['materials'])):
            task = assert_ok(command(learner, task, 'readMaterial', index=index))
    return assert_ok(command(learner, task, 'completeLearning', checkinConfirmed=task['completionMode'] == 'checkin'))


def test_reading_complete_idempotency_and_novice_isolation(exploration):
    _, learner, _ = exploration
    task_id, _, _ = publish(exploration)
    task = read(learner, task_id)
    assert task['status'] == 'active' and task['completionMode'] == 'learning'
    assert task['experience'] == task['points'] == 0
    assert command(learner, task, 'completeLearning').status_code == 409
    task = assert_ok(command(learner, task, 'readMaterial', index=0))
    assert task['openedMaterials'] == [0] and task['claimed']
    key = str(uuid.uuid4())
    body = dict(command='completeLearning', taskId=task_id, versionId=task['versionId'], revision=task['revision'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: assert_ok(post(learner, 'me/exploration', body, key)), range(2)))
    assert results[0]['status'] == results[1]['status'] == 'completed'
    assert results[0]['revision'] == results[1]['revision']
    from test_course_workspace import identity
    from journey_api.models import Role
    denied = learner[0].get('/api/v1/me/novice/tasks')
    assert denied.status_code == 403 and denied.json()['error']['code'] == 'COMPANY_ACCOUNT_REQUIRED'
    corporate, _ = identity(ORGANIZATION_ID, Role.LEARNER, '新手村学员')
    listing = assert_ok(corporate.get('/api/v1/me/novice/tasks'))
    assert task_id not in {item['id'] for item in listing['items']}
    assert corporate.get('/api/v1/me/novice/tasks/' + task_id).status_code == 404
    assert command(learner, task, 'readMaterial', index=0).status_code == 409


def test_checkin_requires_explicit_confirmation_and_keeps_no_fake_review(exploration):
    _, learner, _ = exploration
    task_id, _, _ = publish(exploration, 'checkin', reviewMode='ai')
    task = read(learner, task_id)
    assert command(learner, task, 'completeLearning').status_code == 422
    task = assert_ok(command(learner, task, 'completeLearning', checkinConfirmed=True))
    assert task['status'] == 'completed' and task['checkinConfirmed']
    with SessionLocal() as session:
        assert session.scalar(select(Review.id).where(Review.assignment_id == uuid.UUID(task['assignmentId']))) is None


def decide_submission(staff, task, decision):
    with SessionLocal() as session:
        review_id = session.scalar(select(Review.id).where(Review.assignment_id == uuid.UUID(task['assignmentId']))
            .order_by(Review.assigned_at.desc()).limit(1))
    detail = assert_ok(staff[0].get('/api/v1/review-admin/reviews/' + str(review_id)))
    lease = assert_ok(post(staff, f'review-admin/reviews/{review_id}/claim', dict(action='acquire', expected_revision=detail['revision'])))
    assert_ok(post(staff, f'review-admin/reviews/{review_id}/decision', dict(expected_revision=lease['revision'],
        claim_token=lease['token'], decision=decision, feedback='请补充结果说明和实际完成情况，便于核对。',
        reasons=['依据或论证不足'] if decision == 'REQUEST_REVISION' else [])))


def test_assessment_real_review_return_and_resubmit(exploration):
    staff, learner, _ = exploration
    task_id, _, _ = publish(exploration, 'assessment', assessmentUrl='https://example.com/test')
    task = assert_ok(command(learner, read(learner, task_id), 'claim'))
    assert command(learner, task, 'submit', answer='   ').status_code == 422
    for decision in ('REQUEST_REVISION', 'APPROVE'):
        task = assert_ok(command(learner, task, 'submit', answer='测试已完成，结果链接 https://example.com/result'))
        assert task['status'] == 'pending'
        decide_submission(staff, task, decision)
        task = read(learner, task_id)
        assert task['status'] == ('returned' if decision == 'REQUEST_REVISION' else 'completed')
    assert task['submissionCount'] == 2
    assert [item['status'] for item in task['activityRecords']] == ['NEEDS_REVISION', 'COMPLETED']
    assert [item['decision'] for item in task['feedbackRecords']] == ['REVISION_REQUIRED', 'PASS']
    treasures = assert_ok(learner[0].get('/api/v1/me/exploration', params={'command': 'treasures'}))['treasures']
    assert treasures['count'] <= 4


def test_unpublished_draft_is_hidden_and_restore_uses_published_order(exploration):
    staff, learner, _ = exploration
    task_id, live, content = publish(exploration)
    assert live['learnerHallCamp'] == 'exploration'
    claimed = assert_ok(command(learner, read(learner, task_id), 'claim'))
    content.update(title='尚未发布的课程标题', order=1)
    draft = assert_ok(staff[0].put('/api/v1/review-admin/tasks/' + task_id, headers={'X-CSRF-Token': staff[1]},
        json={'id': task_id, 'expected_revision': live['revision'], 'content': content}))
    assert read(learner, task_id)['title'] == '动态探索营课程'
    old_order = claimed['order']
    archived = assert_ok(post(staff, f'review-admin/tasks/{task_id}/archive', dict(expected_revision=draft['revision'], archived=True)))
    assert archived['learnerHallCamp'] is None
    assert read(learner, task_id)['assignmentId'] == claimed['assignmentId']
    restored = assert_ok(post(staff, f'review-admin/tasks/{task_id}/archive', dict(expected_revision=archived['revision'], archived=False)))
    assert restored['learnerHallCamp'] == 'exploration'
    assert restored['publishedOrder'] == old_order
    assert_ok(post(staff, f'review-admin/tasks/{task_id}/delete', dict(expected_revision=restored['revision'])))
    assert learner[0].get('/api/v1/me/exploration', params={'command':'learnerTask','taskId':task_id}).status_code == 404
    with SessionLocal() as session:
        assert session.get(Assignment, uuid.UUID(claimed['assignmentId'])) is not None


def test_large_material_real_upload_range_and_unpublished_acl(exploration):
    staff, learner, _ = exploration
    raw = b'x' * (2 * 1024 * 1024 + 1)
    uploaded = assert_ok(staff[0].post('/api/v1/review-admin/exploration/materials?name=training.mp4', content=raw,
        headers={'X-CSRF-Token':staff[1], 'Content-Type':'video/mp4'}))
    path = '/api/v1/me/exploration/materials/' + uploaded['id']
    assert learner[0].get(path).status_code == 404
    task_id, _, _ = publish(exploration, materials=[uploaded])
    metadata = assert_ok(learner[0].get('/api/v1/me/exploration', params={'command':'material','taskId':task_id,'index':0}))
    assert metadata['id'] == uploaded['id']
    response = learner[0].get(path + '?inline=1', headers={'Range':'bytes=1-5'})
    assert response.status_code == 206 and response.content == b'xxxxx'
    assert response.headers['content-range'] == f'bytes 1-5/{len(raw)}'
    assert learner[0].head(path).headers['content-length'] == str(len(raw))
    assert learner[0].get(path, headers={'Range':'bytes=999999999-'}).status_code == 416


@pytest.mark.parametrize('count', [1, 2, 3, 8])
def test_treasures_unique_once_and_short_catalog_can_graduate(count):
    entries = [SimpleNamespace(task_id=str(index)) for index in range(count)]
    entries.append(SimpleNamespace(task_id='exam'))
    completed = [(str(index), f'2026-11-17T10:00:{index:02}', '课程') for index in reversed(range(count))]
    completed.append(('exam', '2026-11-17T11:00:00', '结业测试'))
    game = dict(attempts=[], drops=[], ruleVersion=2)
    settle_treasures(game, entries, completed, exam_ids={'exam'})
    original = list(game['drops'])
    assert {drop['treasureId'] for drop in original} == {'compass','crystal','starmap','key'}
    assert len(original) == 4 and all(drop['taskId'] != 'exam' for drop in original)
    settle_treasures(game, entries, completed, exam_ids={'exam'})
    assert game['drops'] == original and len(game['attempts']) == count


def test_real_ai_failure_is_saved_without_completing_task(exploration, monkeypatch):
    from journey_api.config import get_settings
    from journey_api.errors import ApiError
    class FailedReviewer:
        def review(self, *_):
            raise ApiError(503, 'AI_UNAVAILABLE', '模型服务暂时不可用。')
    monkeypatch.setattr('journey_api.ai_self_check_clients.get_reviewer', lambda: FailedReviewer())
    settings = get_settings().model_copy(update={"ai_self_check_enabled": True})
    monkeypatch.setattr('journey_api.exploration_ai_self_check.get_settings', lambda: settings)
    _, learner, _ = exploration
    task_id, _, _ = publish(exploration, 'assessment', reviewMode='ai', rubric=[
        dict(id='result', name='结果说明', points=100, description='核对测试结果与任务要求。')])
    task = assert_ok(command(learner, read(learner, task_id), 'claim'))
    checked = assert_ok(command(learner, task, 'selfCheck', answer='测试结果已经完成，等待审核确认。'))
    assert checked['record']['status'] == 'FAILED' and checked['record']['mode'] == 'AI'
    assert checked['task']['status'] == 'active'
    history = assert_ok(learner[0].get('/api/v1/me/exploration', params={'command':'selfCheckHistory','taskId':task_id}))
    assert history['items'][0]['id'] == checked['record']['id']


def test_retired_ai_assessment_accepts_human_submission_without_any_self_check(exploration, monkeypatch):
    from journey_api.config import get_settings
    from journey_api.review_admin_models import PublishedTaskContent
    from test_exploration_ai_completion import RUBRIC

    staff, learner, _ = exploration
    task_id, live, _ = publish(exploration, "assessment", reviewMode="ai", rubric=RUBRIC)
    original = assert_ok(command(learner, read(learner, task_id), "claim"))
    assert original["reviewMode"] == "AI"
    with SessionLocal() as session:
        published = session.get(PublishedTaskContent, uuid.UUID(live["versionId"])).content

    monkeypatch.setattr(get_settings(), "exploration_manual_review_only", True)
    monkeypatch.setattr(get_settings(), "exploration_unlock_on_submission", True)
    task = read(learner, task_id)
    assert task["assignmentId"] == original["assignmentId"] and task["versionId"] == original["versionId"]
    assert task["reviewMode"] == "HUMAN" and all("AI" not in item for item in task["requirements"])
    assert command(learner, task, "selfCheck", answer="任务已完成").status_code == 410
    assert post(learner, f"me/assignments/{task['assignmentId']}/ai-self-checks",
                {"document_url": "https://example.feishu.cn/docx/ArchivedLearningTask"}).status_code == 410
    pending = assert_ok(command(learner, task, "submit", answer="已经完成测试。"))
    assert pending["status"] == "pending"
    decide_submission(staff, pending, "APPROVE")
    assert read(learner, task_id)["status"] == "completed"
    with SessionLocal() as session:
        assert session.get(PublishedTaskContent, uuid.UUID(live["versionId"])).content == published


def test_prior_ai_answer_can_be_submitted_for_human_review_after_cutover(exploration, monkeypatch):
    from journey_api.config import get_settings
    from test_exploration_ai_completion import attempt

    staff, learner, _ = exploration
    case = attempt(exploration, score=20)
    task_id = case["task"]["id"]
    monkeypatch.setattr(get_settings(), "exploration_manual_review_only", True)
    monkeypatch.setattr(get_settings(), "exploration_unlock_on_submission", True)
    task = read(learner, task_id)
    assert task["status"] == "active" and task["reviewMode"] == "HUMAN"
    assert task["answer"] == case["answer"] and task["submissionCount"] == 0
    pending = assert_ok(command(learner, task, "submit", answer=task["answer"]))
    assert pending["status"] == "pending" and pending["submissionCount"] == 1
    decide_submission(staff, pending, "APPROVE")
    assert read(learner, task_id)["status"] == "completed"


def test_pending_review_survives_manual_review_cutover_and_preserves_submission(exploration, monkeypatch):
    from journey_api.config import get_settings
    staff, learner, _ = exploration
    task_id, live, _ = publish(exploration, "assessment", title="结业测试")
    claimed = assert_ok(command(learner, read(learner, task_id), "claim"))
    pending = assert_ok(command(learner, claimed, "submit", answer="我已在切换前提交本次测验。"))
    assert pending["status"] == "pending"
    monkeypatch.setattr(get_settings(), "exploration_manual_review_only", True)
    monkeypatch.setattr(get_settings(), "exploration_unlock_on_submission", True)
    after = read(learner, task_id)
    assert after["status"] == "pending" and after["reviewMode"] == "HUMAN"
    assert after["submissionHistory"] == pending["submissionHistory"] and after["versionId"] == live["versionId"]
    decide_submission(staff, after, "APPROVE")
    snapshot = assert_ok(learner[0].get('/api/v1/me/exploration'))
    assert snapshot["items"][0]["status"] == "completed"
    assert snapshot["treasures"]["graduation"]["completedTasks"] == 1



def test_prior_graded_exam_remains_passed_without_new_review(exploration, monkeypatch):
    from journey_api import review_admin_routes
    from journey_api.ai_rubric_materials import prepare_ai_rubric
    from test_exploration_ai_completion import attempt, finish

    def historical_snapshot(content, *, allow_incomplete=False):
        data = {**content, "reviewMode": "ai", "title": "结业测试"}
        return {**data, "aiRubricSnapshot": prepare_ai_rubric(data)}

    with monkeypatch.context() as old_version:
        old_version.setattr(review_admin_routes, "canonicalize_ai_rubric", historical_snapshot)
        case = attempt(exploration)
        # Seed an authentic, database-validated historical pass using the old
        # offline completion fixture; the retired learner endpoint stays closed.
        assert finish(case)["source"] == "AI"
    from journey_api.config import get_settings
    monkeypatch.setattr(get_settings(), "exploration_manual_review_only", True)
    learner = case["learner"]
    assert read(learner, case["task"]["id"])["status"] == "completed"
    view = assert_ok(learner[0].get('/api/v1/me/exploration', params={'command': 'treasures'}))['treasures']
    assert view['graduation']['status'] == 'NOT_REQUIRED' and view['graduation']['completedTasks'] == 1
    assert view['count'] == 0  # The only task is the exam, so no treasure can drop.


@pytest.mark.parametrize('previously_assessed', [True, False], ids=['republished-as-reading', 'reading-from-first-publication'])
def test_graduation_counts_the_same_completed_cards_as_the_learner_list(exploration, previously_assessed, graduation_clock):
    from journey_api.models import ExternalIdentity
    from test_exploration_sequence import republish

    _, learner, _ = exploration
    with SessionLocal.begin() as session:
        session.scalars(select(ExternalIdentity).where(
            ExternalIdentity.organization_id == ORGANIZATION_ID,
            ExternalIdentity.provider == 'NICKNAME_PHONE')).one().provider = 'PHONE_PASSWORD'

    for number in range(1, 7):
        task_id, _, _ = publish(exploration, title=f'探索关卡 {number}')
        finish_for_unlock(learner, task_id)
    mode = 'assessment' if previously_assessed else 'learning'
    exam_id, live, content = publish(exploration, mode, title='结业测试')
    if previously_assessed:
        republish(exploration, exam_id, live, content, completionMode='learning', assessmentUrl='')

    def check_cards(expected_done, expected_total, status):
        snapshot = assert_ok(learner[0].get('/api/v1/me/exploration'))
        graduation = snapshot['treasures']['graduation']
        assert sum(task['status'] == 'completed' for task in snapshot['items']) == graduation['completedTasks'] == expected_done
        assert len(snapshot['items']) == graduation['totalTasks'] == expected_total
        assert graduation['status'] == status
        assert snapshot['treasures']['count'] == 4

    check_cards(6, 7, 'LOCKED')
    assert post(learner, 'me/exploration', {'command': 'unlockGraduation'}).status_code == 409
    exam = finish_for_unlock(learner, exam_id)
    assert exam['status'] == 'completed' and exam['submissionCount'] == 0
    check_cards(7, 7, 'AVAILABLE')

    earlier, _, _ = publish(exploration, title='新加入的前置阅读', order=1)
    check_cards(7, 8, 'LOCKED')
    assert post(learner, 'me/exploration', {'command': 'unlockGraduation'}).status_code == 409
    finish_for_unlock(learner, earlier)
    check_cards(8, 8, 'AVAILABLE')
    assert assert_ok(post(learner, 'me/exploration', {'command': 'unlockGraduation'}))['treasures']['graduation']['status'] == 'READY'


def test_graduation_only_requires_currently_published_tasks(exploration, graduation_clock):
    from journey_api.models import ExternalIdentity

    staff, learner, _ = exploration
    with SessionLocal.begin() as session:
        session.scalars(select(ExternalIdentity).where(ExternalIdentity.organization_id == ORGANIZATION_ID,
            ExternalIdentity.provider == 'NICKNAME_PHONE')).one().provider = 'PHONE_PASSWORD'

    def check(done, total, status):
        graduation = assert_ok(learner[0].get('/api/v1/me/exploration',
            params={'command': 'treasures'}))['treasures']['graduation']
        assert (graduation['completedTasks'], graduation['totalTasks'], graduation['status']) == (done, total, status)

    check(0, 0, 'LOCKED')
    assert post(learner, 'me/exploration', {'command': 'unlockGraduation'}).status_code == 409
    task_id, _, _ = publish(exploration, title='团队介绍')
    finish_for_unlock(learner, task_id)
    check(1, 1, 'AVAILABLE')

    exam, live, _ = publish(exploration, 'assessment', title='结业测试')
    assert finish_for_unlock(learner, exam)['status'] == 'pending'
    signout, signout_live, _ = publish(exploration, 'checkin', title='培训签退')
    check(1, 3, 'LOCKED')
    assert_ok(post(staff, f'review-admin/tasks/{signout}/delete', dict(expected_revision=signout_live['revision'])))
    check(1, 2, 'LOCKED')
    assert_ok(post(staff, f'review-admin/tasks/{exam}/archive', dict(expected_revision=live['revision'], archived=True)))
    assert read(learner, exam)['status'] == 'pending'
    check(1, 1, 'AVAILABLE')
    issued = assert_ok(post(learner, 'me/exploration', {'command': 'unlockGraduation'}))['treasures']['graduation']
    assert issued['status'] == 'READY' and issued['code'].startswith('MJ-')


@pytest.mark.parametrize("exploration", ["PHONE_PASSWORD"], indirect=True)
def test_graduation_daily_beijing_window_covers_issuance_and_readback(exploration, graduation_clock):
    from journey_api.models import CompletionCode

    _, learner, _ = exploration
    client, _ = learner
    task_id, _, _ = publish(exploration)
    finish_for_unlock(learner, task_id)
    request_key = str(uuid.uuid4())

    def unlock():
        return post(learner, "me/exploration", {"command": "unlockGraduation"}, request_key)

    def assert_hidden():
        snapshot = assert_ok(client.get("/api/v1/me/exploration"))["treasures"]["graduation"]
        legacy = assert_ok(client.get("/api/v1/me/completion-code"))
        for view in (snapshot, legacy):
            assert view["status"] == "LOCKED" and view["code"] is None
            assert view["timeOpen"] is False
        assert snapshot["completedTasks"] == snapshot["totalTasks"] == 1
        assert snapshot["blockReason"] == "毕业码将于14:00开放领取。"
        denied = unlock()
        assert denied.status_code == 409 and denied.json()["error"]["code"] == "GRADUATION_LOCKED"
        return snapshot

    graduation_clock("2026-12-13T05:59:59.999999Z")
    locked = assert_hidden()
    assert datetime.fromisoformat(locked["nextTimeChangeAt"]) == datetime(2026, 12, 13, 6, tzinfo=UTC)
    with SessionLocal() as session:
        assert session.scalar(select(CompletionCode.id).where(CompletionCode.organization_id == ORGANIZATION_ID)) is None

    graduation_clock("2026-12-13T06:00:00Z")
    available = assert_ok(client.get("/api/v1/me/exploration", params={"command": "treasures"}))["treasures"]["graduation"]
    assert available["timeOpen"] is True and available["status"] == "AVAILABLE"
    assert datetime.fromisoformat(available["serverNow"]) == datetime(2026, 12, 13, 6, tzinfo=UTC)
    assert datetime.fromisoformat(available["nextTimeChangeAt"]) == datetime(2026, 12, 13, 16, tzinfo=UTC)
    assert assert_ok(client.get("/api/v1/me/completion-code"))["code"] is None
    issued = assert_ok(unlock())["treasures"]["graduation"]
    assert issued["status"] == "READY" and issued["code"].startswith("MJ-")

    graduation_clock("2026-12-13T06:10:00Z")
    visible = assert_ok(client.get("/api/v1/me/completion-code"))
    assert visible["code"] == issued["code"] and visible["timeOpen"] is True
    graduation_clock("2026-12-13T16:00:00Z")  # Midnight starts a new daily window.
    midnight = assert_hidden()  # Also exercises the previous successful request key.
    assert datetime.fromisoformat(midnight["nextTimeChangeAt"]) == datetime(2026, 12, 14, 6, tzinfo=UTC)
    graduation_clock("2026-12-14T06:15:00Z")
    assert assert_ok(unlock())["treasures"]["graduation"]["code"] == issued["code"]
    assert assert_ok(client.get("/api/v1/me/completion-code"))["expires_at"] == visible["expires_at"]

    # A newly published task must be completed even if a code was issued before it.
    new_task, _, _ = publish(exploration, title="追加阅读任务")
    for view in (assert_ok(client.get("/api/v1/me/exploration"))["treasures"]["graduation"],
                 assert_ok(client.get("/api/v1/me/completion-code"))):
        assert view["timeOpen"] is True and view["status"] == "LOCKED" and view["code"] is None
    finish_for_unlock(learner, new_task)
    assert assert_ok(client.get("/api/v1/me/completion-code"))["code"] == issued["code"]


@pytest.mark.parametrize('phone', [True, False])
def test_graduation_real_code_identity_and_preserved_legacy_state(exploration, monkeypatch, phone, graduation_clock):
    from journey_api.auth import Actor
    from journey_api.exploration_service import treasure_view, unlock_graduation
    from journey_api.exploration_models import ExplorationProgress
    from journey_api.models import CompletionCode, Enrollment, ExternalIdentity, Role
    staff, learner, author = exploration
    task_id, _, _ = publish(exploration)
    task = finish_for_unlock(learner, task_id)
    exam_id, _, _ = publish(exploration, 'assessment', title='结业测试')
    pending = finish_for_unlock(learner, exam_id)
    blocked = assert_ok(learner[0].get('/api/v1/me/exploration', params={'command': 'treasures'}))['treasures']
    assert blocked['graduation']['status'] == 'LOCKED' and blocked['graduation']['completedTasks'] == 1
    decide_submission(staff, pending, 'REQUEST_REVISION')
    assert post(learner, 'me/exploration', {'command': 'unlockGraduation'}).status_code == 409
    resubmitted = finish_for_unlock(learner, exam_id)
    decide_submission(staff, resubmitted, 'APPROVE')
    with SessionLocal.begin() as session:
        assignment = session.get(Assignment, uuid.UUID(task['assignmentId']))
        user_id = session.get(Enrollment, assignment.enrollment_id).learner_id
        actor = Actor(id=user_id, organization_id=ORGANIZATION_ID, roles=frozenset({Role.LEARNER}), display_name='学员')
        identity = session.scalar(select(ExternalIdentity).where(ExternalIdentity.user_id == user_id))
        identity.provider = 'PHONE_PASSWORD' if phone else 'FEISHU'
        result = unlock_graduation(session, actor)['graduation']
        assert result['status'] == ('READY' if phone else 'NOT_REQUIRED')
        code = session.scalar(select(CompletionCode).where(CompletionCode.user_id == user_id))
        if not phone:
            assert code is None
            return
        assert result['code'].startswith('MJ-') and len(result['code']) == 11
        original_hash = code.code_hash
        assert unlock_graduation(session, actor)['graduation']['code'] == result['code']
        progress = session.get(ExplorationProgress, (ORGANIZATION_ID, user_id))
        progress.unlocked_at = None
        assert treasure_view(session, actor)['graduation']['status'] == 'READY'
        assert code.code_hash == original_hash
        code.used_at, code.migrated_to_user_id = datetime.now(UTC), author
        assert treasure_view(session, actor)['graduation']['status'] == 'MIGRATED'


def test_explicit_seed_is_rerunnable_and_preserves_admin_edits(exploration):
    from scripts.import_exploration_catalog import import_catalog
    from journey_api.models import TaskDefinition
    from journey_api.review_admin_models import ReviewAdminTask
    _, _, author = exploration
    with SessionLocal.begin() as session:
        first = import_catalog(session, ORGANIZATION_ID, author, author)
        seeded = session.scalar(select(TaskDefinition).where(TaskDefinition.organization_id == ORGANIZATION_ID,
            TaskDefinition.stable_key == 'EXPLORATION-DYNAMIC-20261117-01'))
        profile = session.get(ReviewAdminTask, seeded.id)
        profile.content = {**profile.content, 'title': '管理员已经更改的课程标题'}
        profile.revision += 1
    with SessionLocal.begin() as session:
        second = import_catalog(session, ORGANIZATION_ID, author, author)
        assert not second['inserted'] and len(second['preserved']) == 8
        profile = session.get(ReviewAdminTask, seeded.id)
        assert profile.content['title'] == '管理员已经更改的课程标题'


def test_reference_requirements_and_criteria_are_exact_without_rewriting_snapshots(exploration, monkeypatch):
    from journey_api.config import get_settings
    monkeypatch.setattr(get_settings(), "exploration_manual_review_only", True)
    from journey_api.models import TaskDefinition
    from journey_api.review_admin_models import PublishedTaskContent
    _, learner, _ = exploration
    expected_default = {
        'learning': ['打开并学习全部有效学习材料。', '学完后点击进入下一板块，无需文字作业或人工审核。'],
        'checkin': ['完成培训签退，并成功进入项目培训群。', '确认已经进入项目培训群后完成本任务，无需文字作业。'],
        'assessment': ['打开测试文档，按文档要求完成测试。', '提交测试结果、结果链接或简短说明，等待审核。'],
    }
    expected_seed = {
        'learning': ['逐项打开并学习本任务的学习材料。', '学完后进入下一板块，无需提交文字作业或等待人工审核。'],
        'checkin': ['扫码签退，填写的手机号须与招聘时预留号码一致。',
            '签退后查看入项邀请、项目信息和负责人，并加入项目培训群；看不到项目请在培训群反馈。',
            '确认已经成功进入项目培训群后，完成培训签退。'],
        'assessment': ['阅读福利与实用信息学习材料。', '打开培训测试文档，按文档要求完成测试。',
            '提交测试结果、结果截图链接或简短说明，等待审核。'],
    }
    for mode in expected_default:
        task_id, live, _ = publish(exploration, mode)
        task = read(learner, task_id)
        assert task['requirements'] == expected_default[mode]
        assert task['criteria'] == (['完成测试并提交结果，由审核人确认。'] if mode == 'assessment' else expected_default[mode])
        finish_for_unlock(learner, task_id)
        task_id, live, _ = publish(exploration, mode, legacy_empty_requirements=True)
        assert read(learner, task_id)['requirements'] == expected_seed[mode]
        with SessionLocal() as session:
            assert session.get(PublishedTaskContent, uuid.UUID(live['versionId'])).content['requirements'] == []
        finish_for_unlock(learner, task_id)
    task_id, _, _ = publish(exploration, 'assessment', reviewMode='ai', rubric=[dict(
        id='result', name='结果说明', points=100, description='核对测试结果与任务要求。')])
    assert read(learner, task_id)['criteria'] == ['完成测试并提交结果，由审核人确认。']


def test_editing_legacy_seed_preserves_same_mode_and_resets_changed_mode_requirements(exploration):
    from journey_api.review_admin_models import PublishedTaskContent
    staff, learner, author = exploration
    task_id, live, content = publish(exploration, 'assessment', legacy_empty_requirements=True)

    def save(revision, fields):
        return assert_ok(staff[0].put('/api/v1/review-admin/tasks/' + task_id,
            headers={'X-CSRF-Token': staff[1]},
            json={'id': task_id, 'expected_revision': revision, 'content': fields}))

    first = save(live['revision'], content)
    assert first['requirements'] == ['阅读福利与实用信息学习材料。', '打开培训测试文档，按文档要求完成测试。',
        '提交测试结果、结果截图链接或简短说明，等待审核。']
    custom = ['管理员明确配置的本阶段任务要求。']
    second = save(first['revision'], {**content, 'requirements': custom})
    third = save(second['revision'], content)
    assert third['requirements'] == custom
    changed = {**content, 'completionMode': 'learning', 'requirements': custom}
    fourth = save(third['revision'], changed)
    assert fourth['requirements'] == ['打开并学习全部有效学习材料。', '学完后点击进入下一板块，无需文字作业或人工审核。']
    assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish', dict(expected_revision=fourth['revision'],
        reviewed_by=str(author), verified_material_urls=['https://example.com/learning'])))
    assert read(learner, task_id)['requirements'] == fourth['requirements']
    with SessionLocal() as session:
        original = session.get(PublishedTaskContent, uuid.UUID(live['versionId']))
        assert original.content['requirements'] == [] and original.content['completionMode'] == 'assessment'
