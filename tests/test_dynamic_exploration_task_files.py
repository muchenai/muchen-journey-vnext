"""Task question files stay separate from learning evidence and obey version gates."""
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from journey_api.db import SessionLocal
from journey_api.models import Review, Submission, TaskVersion
from journey_api.review_admin_models import PublishedTaskContent
from test_dynamic_exploration import command, exploration, finish_for_unlock, post, publish, read
from test_wp09_feishu_identity import assert_ok


def upload(staff, name='questions.docx', raw=b'Task questions and written answers'):
    return assert_ok(staff[0].post('/api/v1/review-admin/exploration/materials', params={'name': name},
        content=raw, headers={'X-CSRF-Token': staff[1],
            'Content-Type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}))


def save(staff, task_id, revision, content):
    return staff[0].put('/api/v1/review-admin/tasks/' + task_id, headers={'X-CSRF-Token': staff[1]},
        json={'id': task_id, 'expected_revision': revision, 'content': content})


def test_video_poster_survives_save_publish_and_learner_projection(exploration):
    from test_admin_video_size import ASSETS, VIDEO, VIDEO_POSTER, chunk, write
    staff, learner, _ = exploration
    upload = assert_ok(write(staff, 'post', ASSETS, {'name': 'lesson.mp4', 'purpose': 'exploration', 'size': len(VIDEO)}))
    path = ASSETS + '/' + upload['id']
    assert_ok(chunk(staff, path, 0, VIDEO))
    uploaded = assert_ok(write(staff, 'post', path + '/complete', {}))
    video = {key: uploaded[key] for key in ('id', 'name', 'mime', 'type', 'size', 'url')}
    video['poster'] = VIDEO_POSTER
    task_id, published_task, _ = publish(exploration, 'assessment', materials=[video], taskFiles=[video])
    assert published_task['materials'][0]['poster'] == VIDEO_POSTER
    task = read(learner, task_id)
    assert task['materials'][0]['poster'] == task['taskFiles'][0]['poster'] == VIDEO_POSTER


def test_uploaded_handout_is_independent_and_completed_course_keeps_pinned_files(exploration):
    staff, learner, author = exploration
    raw = b'Question 1: explain your answer.\n' * 100000
    old_file = upload(staff, raw=raw)
    path = '/api/v1/me/exploration/materials/' + old_file['id']
    from journey_api.identity import SESSION_COOKIE, STAFF_SESSION_COOKIE
    staff_headers = {'X-Journey-Session-Scope': 'staff',
        'Cookie': STAFF_SESSION_COOKIE + '=' + staff[0].cookies.get(SESSION_COOKIE)}
    admin_path = '/api/v1/review-admin/exploration/materials/' + old_file['id']
    assert staff[0].get(admin_path, headers=staff_headers).content == raw
    assert staff[0].head(admin_path, headers=staff_headers).headers['content-length'] == str(len(raw))
    assert staff[0].get(path, headers=staff_headers).status_code == 403
    assert learner[0].get(admin_path).status_code == learner[0].head(admin_path).status_code == 403
    assert learner[0].get(path).status_code == 404
    task_id, live, content = publish(exploration, 'assessment', taskFiles=[old_file])
    task = read(learner, task_id)
    assert task['materials'][0]['name'] == '课程材料'
    assert task['taskFiles'][0]['name'] == 'questions.docx'
    metadata = assert_ok(learner[0].get('/api/v1/me/exploration', params={
        'command': 'material', 'taskId': task_id, 'index': 0, 'group': 'task'}))
    assert metadata['id'] == old_file['id'] and metadata['size'] == len(raw)
    response = learner[0].get(path, headers={'Range': 'bytes=0-9'})
    assert response.status_code == 206 and response.content == raw[:10]
    assert learner[0].head(path).headers['content-length'] == str(len(raw))
    task = assert_ok(command(learner, task, 'claim'))
    assert task['openedMaterials'] == []
    assert task['completionMode'] == 'learning' and task['reviewMode'] == 'NONE'
    assert command(learner, task, 'draft', answer='不需要作答').status_code == 409
    new_file = upload(staff, 'revised-questions.docx', b'New questions')
    updated = {**content, 'taskFiles': [new_file]}
    draft = assert_ok(save(staff, task_id, live['revision'], updated))
    assert read(learner, task_id)['taskFiles'] == task['taskFiles']
    assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish', {
        'expected_revision': draft['revision'], 'reviewed_by': str(author),
        'verified_material_urls': ['https://example.com/learning']}))
    revised = read(learner, task_id)
    assert revised['assignmentId'] == task['assignmentId'] and revised['versionId'] != task['versionId']
    assert revised['answer'] == ''
    assert revised['taskFiles'][0]['id'] == new_file['id']
    new_path = '/api/v1/me/exploration/materials/' + new_file['id']
    assert learner[0].get(path).status_code == 404
    assert learner[0].get(new_path).content == b'New questions'
    task = assert_ok(command(learner, revised, 'completeLearning'))
    draft = assert_ok(save(staff, task_id, draft['revision'], {**updated, 'completionMode': 'learning'}))
    assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish', {
        'expected_revision': draft['revision'], 'reviewed_by': str(author),
        'verified_material_urls': ['https://example.com/learning']}))
    assert read(learner, task_id)['versionId'] == revised['versionId']
    with SessionLocal() as session:
        assert not session.scalar(select(Review.id).where(Review.assignment_id == uuid.UUID(task['assignmentId'])))
        assert any(item['source_label']=='任务讲义' for item in session.get(TaskVersion, uuid.UUID(revised['versionId'])).learning_materials)
    archived = assert_ok(post(staff, f'review-admin/tasks/{task_id}/archive',
        {'expected_revision': draft['revision'], 'archived': True}))
    assert read(learner, task_id)['taskFiles'] == revised['taskFiles']
    assert learner[0].get(new_path).content == b'New questions'
    assert archived['status'] == 'archived'


def test_locked_task_file_is_hidden_and_cannot_be_downloaded_by_id(exploration):
    from journey_api.models import Role, RoleAssignment, User
    staff, learner, author = exploration
    first, _, _ = publish(exploration)
    question_file = upload(staff)
    task_id, _, _ = publish(exploration, 'assessment', taskFiles=[question_file])
    snapshot = assert_ok(learner[0].get('/api/v1/me/exploration'))
    locked = next(item for item in snapshot['items'] if item['id'] == task_id)
    assert locked['status'] == 'locked' and locked['taskFiles'] == []
    assert locked['taskFileCount'] == 1 and question_file['url'] not in str(locked)
    metadata = {'command': 'material', 'taskId': task_id, 'index': 0, 'group': 'task'}
    assert learner[0].get('/api/v1/me/exploration', params=metadata).status_code == 409
    path = '/api/v1/me/exploration/materials/' + question_file['id']
    assert learner[0].get(path).status_code == 404
    assert learner[0].head(path).status_code == 404
    # A staff member's learner entry must still obey its learning-stage gate.
    with SessionLocal.begin() as session:
        organization_id = session.get(User, author).organization_id
        user_id = session.scalar(select(User.id).where(User.organization_id == organization_id, User.id != author))
        session.add(RoleAssignment(id=uuid.uuid4(), organization_id=organization_id, user_id=user_id, role=Role.REVIEWER))
    assert learner[0].get(path).status_code == learner[0].head(path).status_code == 404
    assert learner[0].get('/api/v1/review-admin/exploration/materials/' + question_file['id']).status_code == 403
    finish_for_unlock(learner, first)
    assert assert_ok(learner[0].get('/api/v1/me/exploration', params=metadata))['id'] == question_file['id']
    assert learner[0].get(path).status_code == 200


def test_checkin_clears_question_files_and_test_link(exploration):
    staff, learner, _ = exploration
    question_file = upload(staff)
    task_id, _, _ = publish(exploration, 'checkin', taskFiles=[question_file,
        {'id': 'unused-question-link', 'name': '已取消的题目链接', 'type': 'link', 'url': 'https://example.com/questions'}],
        assessmentUrl='not-a-valid-url')
    task = read(learner, task_id)
    assert task['taskFiles'] == [] and task['assessmentUrl'] is None
    assert learner[0].get('/api/v1/me/exploration', params={
        'command': 'material', 'taskId': task_id, 'index': 0, 'group': 'task'}).status_code == 404
    assert learner[0].get('/api/v1/me/exploration/materials/' + question_file['id']).status_code == 404
    metadata = assert_ok(learner[0].get('/api/v1/me/exploration', params={
        'command': 'material', 'taskId': task_id, 'index': 0}))
    assert metadata['name'] == '课程材料'
    with SessionLocal() as session:
        published = session.get(PublishedTaskContent, uuid.UUID(task['versionId']))
        assert published.content['taskFiles'] == [] and published.content['assessmentUrl'] == ''
    assert finish_for_unlock(learner, task_id)['status'] == 'completed'


@pytest.mark.parametrize('extra_material', [False, True])
def test_handout_task_completes_directly_and_retries_only_once(exploration, extra_material):
    staff, learner, _ = exploration
    handout = upload(staff, name='课程讲义.docx', raw=b'course handout')
    path = '/api/v1/me/exploration/materials/' + handout['id']
    assert learner[0].get(path).status_code == 404
    materials = [dict(id='extra', name='补充视频', type='link', url='https://example.test/watch')] if extra_material else []
    link = dict(id='cloud', name='云端讲义', type='link', url='https://example.test/handout')
    reference = 'https://example.test/optional-test'
    task_id, _, _ = publish(exploration, 'learning', materials=materials, taskFiles=[handout, link], assessmentUrl=reference)
    next_id, _, _ = publish(exploration, 'assessment')
    task = read(learner, task_id)
    assert not task['claimed'] and not task['openedMaterials'] and task['assessmentUrl'] == reference
    assert [file['name'] for file in task['taskFiles']] == ['课程讲义.docx','云端讲义']
    assert task['reviewMode'] == 'NONE' and task['requirements'] == ['阅读任务文件中的讲义，学完后点击「完成任务」。']
    metadata = assert_ok(learner[0].get('/api/v1/me/exploration', params=dict(command='material',taskId=task_id,group='task',index=0)))
    assert metadata['id'] == handout['id'] and learner[0].get(path).content == b'course handout'
    assert learner[0].get('/api/v1/me/exploration', params={'command':'task','taskId':next_id}).status_code == 409
    command_body = dict(command='completeLearning', taskId=task_id, versionId=task['versionId'], revision=None)
    retry = str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        completed, again = list(pool.map(lambda _: assert_ok(post(learner, 'me/exploration', command_body, retry)), range(2)))
    assert completed['status'] == again['status'] == 'completed' and completed['revision'] == again['revision']
    assert completed['claimed'] and completed['feedbackRecords'] == [] and completed['submissionCount'] == 0
    assert completed['openedMaterials'] == [] and completed['points'] == completed['experience'] == 0
    assert read(learner,next_id)['status'] == 'active'
    assert assert_ok(command(learner, completed, 'completeLearning'))['revision'] == completed['revision']
    with SessionLocal() as session:
        assignment_id = uuid.UUID(completed['assignmentId'])
        assert not session.scalar(select(Submission).where(Submission.assignment_id==assignment_id))
        assert not session.scalar(select(Review).where(Review.assignment_id==assignment_id))
        edition = session.get(TaskVersion, uuid.UUID(task['versionId']))
        assert len(edition.learning_materials) == 3 + len(materials)
        assert edition.learning_materials[-2]['source_label'] == '任务讲义'


def test_new_assessment_requires_questions_and_verifies_all_resource_links(exploration):
    staff, _, author = exploration
    task_id = str(uuid.uuid4())
    content = {'title': '需要做题的探索课程', 'summary': '阅读材料之后完成选择题或者解答题。',
        'camp': 'exploration', 'completionMode': 'assessment',
        'materials': [{'id': 'learning', 'name': '学习说明', 'type': 'link', 'url': 'https://example.com/read'}]}
    draft = assert_ok(save(staff, task_id, 0, content))
    body = {'expected_revision': draft['revision'], 'reviewed_by': str(author),
        'verified_material_urls': ['https://example.com/read']}
    response = post(staff, f'review-admin/tasks/{task_id}/publish', body)
    assert response.status_code == 422 and '请上传任务文件' in response.text
    submitted = post(staff, f'review-admin/tasks/{task_id}/submit-publication', {
        'expected_revision': draft['revision'], 'verified_material_urls': ['https://example.com/read']})
    assert submitted.status_code == 409 and 'DIRECT_PUBLISH_ONLY' in submitted.text
    content.update(taskFiles=[{'id': 'questions', 'name': '任务题目', 'type': 'link',
        'url': 'https://example.com/questions'}], assessmentUrl='https://example.com/test')
    draft = assert_ok(save(staff, task_id, draft['revision'], content))
    response = post(staff, f'review-admin/tasks/{task_id}/publish', {**body, 'expected_revision': draft['revision']})
    assert response.status_code == 422 and 'MATERIAL_LINK_VERIFICATION_REQUIRED' in response.text
    links = ['https://example.com/read', 'https://example.com/questions', 'https://example.com/test']
    published = assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish',
        {'expected_revision': draft['revision'], 'verified_material_urls': links}))
    assert published['status'] == 'published'
    assert published['taskFiles'][0]['url'] == content['taskFiles'][0]['url']


@pytest.mark.parametrize("state", ["pending", "reviewing", "returned", "approved"])
def test_old_fixed_file_assessment_keeps_history_and_can_complete_without_resubmission(exploration, monkeypatch, state):
    from journey_api import exploration_service, exploration_routes
    from journey_api.models import Evaluation, ReviewStatus

    staff, learner, _ = exploration
    file = upload(staff, '历史讲义.docx', b'handout')
    url = 'https://example.test/old-exam'
    # Model the old release while assembling its immutable snapshot and records.
    def include_legacy_file(session, *_):
        for row in session.new:
            if isinstance(row, PublishedTaskContent):
                row.content = {**row.content, 'completionMode':'assessment', 'taskFiles':[file]}
    event.listen(Session, 'before_flush', include_legacy_file)
    try:
        task_id, _, _ = publish(exploration, 'assessment', assessmentUrl=url)
    finally:
        event.remove(Session, 'before_flush', include_legacy_file)
    feedback = '历史评审记录，反馈继续保留在该学员的提交记录中。'
    with monkeypatch.context() as old_release:
        for module in (exploration_service, exploration_routes):
            old_release.setattr(module, 'completion_mode', lambda content: content.get('completionMode') or 'assessment')
        task = assert_ok(command(learner, read(learner,task_id), 'claim'))
        task = assert_ok(command(learner, task, 'submit', answer='上线前的答卷正文'))
        with SessionLocal() as session:
            review_id = session.scalar(select(Review.id).where(Review.assignment_id == uuid.UUID(task['assignmentId'])))
        review_path = f'review-admin/reviews/{review_id}'
        if state != 'pending':
            detail = assert_ok(staff[0].get('/api/v1/' + review_path))
            lease = assert_ok(post(staff,review_path + '/claim',dict(action='acquire',expected_revision=detail['revision'])))
            if state != 'reviewing':
                decision = 'REQUEST_REVISION' if state == 'returned' else 'APPROVE'
                assert_ok(post(staff,review_path + '/decision',dict(expected_revision=lease['revision'],
                    claim_token=lease['token'], decision=decision, feedback=feedback,
                    reasons=['依据或论证不足'] if state=='returned' else [])))
    task = read(learner,task_id)
    assert task['completionMode'] == 'learning' and task['versionId']
    assert task['assessmentUrl'] == url and task['taskFiles'][0]['id'] == file['id']
    assert task['answer'] == '上线前的答卷正文' and not task['progressionSubmitted'] and task['minimumAnswerLength'] == 0
    assert task['status'] == ('completed' if state == 'approved' else 'active')
    assert command(learner, task, 'submit', answer='再次提交').status_code == 409
    finished = assert_ok(command(learner,task,'completeLearning'))
    assert finished['status'] == 'completed' and finished['submissionCount'] == 1
    assert finished['submissionHistory'][0]['body'] == finished['answer'] == '上线前的答卷正文'
    assert assert_ok(command(learner,finished,'completeLearning'))['revision'] == finished['revision']
    with SessionLocal() as session:
        review = session.get(Review,review_id)
        if state in ('returned','approved'):
            assert review.status == ReviewStatus.FINALIZED
            assert finished['feedbackRecords'][0]['text'] == feedback
            assert len(list(session.scalars(select(Evaluation.id).where(Evaluation.review_id==review_id)))) == 1
        else:
            assert review.status == ReviewStatus.SUPERSEDED
            assert not session.scalar(select(Evaluation.id).where(Evaluation.review_id==review_id))
    if state == 'approved':
        assert finished['revision'] == task['revision']


def test_legacy_assessment_without_new_fields_remains_submittable(exploration):
    _, learner, _ = exploration
    def legacy_snapshot(session, *_):
        # Recreate the old JSON format before insert; immutable rows stay intact.
        for row in session.new:
            if isinstance(row, PublishedTaskContent):
                row.content = {key: value for key, value in row.content.items()
                    if key not in {'taskFiles', 'assessmentUrl'}}
    event.listen(Session, 'before_flush', legacy_snapshot)
    try:
        task_id, _, _ = publish(exploration, 'assessment')
    finally:
        event.remove(Session, 'before_flush', legacy_snapshot)
    task = read(learner, task_id)
    assert task['taskFiles'] == [] and task['assessmentUrl'] is None
    task = assert_ok(command(learner, task, 'claim'))
    task = assert_ok(command(learner, task, 'submit', answer='按原任务说明完成作业，提交审核。'))
    assert task['status'] == 'pending'


def test_question_file_reference_and_novice_scope_are_validated(exploration):
    from journey_api.exploration_models import ExplorationMaterial
    from journey_api.models import Organization, User
    staff, learner, _ = exploration
    missing = {'id': 'missing', 'name': '题目文件', 'type': 'file',
        'url': 'exploration-material:' + str(uuid.uuid4())}
    task_id = str(uuid.uuid4())
    content = {'title': '探索课程', 'summary': '阅读材料之后完成作业。',
        'camp': 'exploration', 'completionMode': 'assessment', 'taskFiles': [missing]}
    response = save(staff, task_id, 0, content)
    assert response.status_code == 422 and 'INVALID_MATERIAL' in response.text
    response = save(staff, task_id, 0, {**content, 'camp': 'novice'})
    assert response.status_code == 422
    response = save(staff, task_id, 0, {**content, 'taskFiles': [missing] * 21})
    assert response.status_code == 422
    foreign_org, foreign_author, foreign_file = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with SessionLocal.begin() as session:
        session.add(Organization(id=foreign_org, name='其他组织'))
        session.flush()
        session.add(User(id=foreign_author, organization_id=foreign_org, display_name='其他发布人'))
        session.flush()
        session.add(ExplorationMaterial(id=foreign_file, organization_id=foreign_org, uploaded_by=foreign_author,
            name='other-questions.txt', kind='file', mime='text/plain', size=1, sha256='0' * 64, content=b'x'))
    foreign = {**missing, 'url': 'exploration-material:' + str(foreign_file)}
    response = save(staff, task_id, 0, {**content, 'taskFiles': [foreign]})
    assert response.status_code == 422 and 'INVALID_MATERIAL' in response.text
    path = '/api/v1/me/exploration/materials/' + str(foreign_file)
    assert learner[0].get(path).status_code == 404
    assert staff[0].get('/api/v1/review-admin/exploration/materials/' + str(foreign_file)).status_code == 404


def test_learning_and_question_file_limits_remain_independent(exploration):
    from journey_api.models import TaskVersion
    _, learner, _ = exploration
    resources = [{'id': str(index), 'name': f'材料 {index}', 'type': 'link',
        'url': f'https://example.com/material/{index}'} for index in range(40)]
    task_id, live, _ = publish(exploration, 'assessment', materials=resources[:20], taskFiles=resources[20:],
        assessmentUrl='https://example.com/test')
    task = read(learner, task_id)
    assert len(task['materials']) == len(task['taskFiles']) == 20
    metadata = assert_ok(learner[0].get('/api/v1/me/exploration', params={
        'command': 'material', 'taskId': task_id, 'index': 19, 'group': 'task'}))
    assert metadata['url'] == resources[-1]['url']
    with SessionLocal() as session:
        version = session.get(TaskVersion, uuid.UUID(live['versionId']))
        assert len(version.learning_materials) == 41
