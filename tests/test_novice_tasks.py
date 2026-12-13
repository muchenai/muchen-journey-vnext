"""Published tasks use real learner assignments, without stealing exploration state."""
import base64
import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import select, func
from journey_api.db import SessionLocal
from journey_api.fixtures import ORGANIZATION_ID
from journey_api.models import Assignment, Enrollment, Review, SubmissionVersion, Submission
from journey_api.review_admin_models import PublishedTaskContent
from test_reviewer_workbench import create_submission, create_linked_reviewer
from test_exploration_review_access import administrator
from test_review_admin import content
from test_wp09_feishu_identity import assert_ok


def post(pair, path, body):
    client, csrf = pair
    return client.post('/api/v1/' + path, json=body,
        headers={'X-CSRF-Token':csrf, 'Idempotency-Key':str(uuid.uuid4())})


@pytest.fixture
def setup():
    author = create_linked_reviewer('新手村发布人')
    staff = administrator(author, ORGANIZATION_ID, 'super_admin')
    task_id = str(uuid.uuid4())
    data = content()
    data.update(domain='项目管理', badges=[{'id':'project','weight':100}])
    file_bytes = b'local practice material'
    data['materials'].append({'id':'file','type':'file','name':'学习资料.txt', 'mime':'text/plain',
        'size':len(file_bytes),'url':'data:text/plain;base64,'+base64.b64encode(file_bytes).decode()})
    png='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='
    data['materials'].append({'id':'image','type':'image','name':'学习图片.png','mime':'image/png',
        'size':len(base64.b64decode(png)),'url':'data:image/png;base64,'+png})
    draft = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{task_id}',
        headers={'X-CSRF-Token':staff[1]}, json={'id':task_id,'expected_revision':0,'content':data}))
    published = assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish',
        {'expected_revision':draft['revision'],'reviewed_by':str(author),'verified_material_urls':['https://example.com/material']}))
    flow = create_submission('novice-'+uuid.uuid4().hex)
    learner = flow['learner'], flow['csrf']
    return staff, learner, task_id, published, data


def read(pair, task_id):
    return assert_ok(pair[0].get(f'/api/v1/me/novice/tasks/{task_id}'))


def claim(pair, task_id, version_id):
    return assert_ok(post(pair, f'me/novice/tasks/{task_id}/claim', {'version_id':version_id}))


def test_private_scoring_answers_are_not_returned_to_novice_learner(setup):
    staff, learner, task_id, published, data = setup
    secret = "发布人的私有标准答案，不得下发给学员。"
    changed = {**data, "reviewMode": "ai", "rubric": [
        dict(id="facts", name="事实准确性", points=100, description=secret)]}
    draft = assert_ok(staff[0].put(f"/api/v1/review-admin/tasks/{task_id}",
        headers={"X-CSRF-Token": staff[1]},
        json={"id": task_id, "expected_revision": published["revision"], "content": changed}))
    assert_ok(post(staff, f"review-admin/tasks/{task_id}/publish",
        dict(expected_revision=draft["revision"], reviewed_by=published["authorId"],
            verified_material_urls=["https://example.com/material"])))
    task = read(learner, task_id)
    assert secret not in str(task)
    assert task["rubric"] == [dict(id="facts", name="事实准确性", points=100, description="")]


def test_mapping_materials_repeat_claim_and_exploration_isolation(setup):
    staff, learner, task_id, published, data = setup
    old_current = assert_ok(learner[0].get('/api/v1/me/current-action'))
    old_enrollments = assert_ok(learner[0].get('/api/v1/me/enrollments'))
    listing = assert_ok(learner[0].get('/api/v1/me/novice/tasks'))
    assert len(listing['directions']) == 8 and 'AI 能力' in listing['directions']
    task = next(t for t in listing['items'] if t['id'] == task_id)
    assert task['title'] == data['title'] and task['category'] == '项目管理'
    assert task['badges'] == [['项目管理',100]] and task['materials'][0]['url'] == data['materials'][0]['url']
    assert 'base64' not in str(task)
    material = assert_ok(learner[0].get(f'/api/v1/me/novice/tasks/{task_id}/materials/1'))
    assert base64.b64decode(material['data']) == b'local practice material'
    assert len(task['materials']) == 3
    image = assert_ok(learner[0].get(f'/api/v1/me/novice/tasks/{task_id}/materials/2'))
    assert image['mime'] == 'image/png' and image['name'] == '学习图片.png'
    assert image['data'] == data['materials'][2]['url'].split(',',1)[1]
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _:claim(learner,task_id,published['versionId']), range(2)))
    assert claims[0]['assignmentId'] == claims[1]['assignmentId']
    assert claims[0]['status'] == 'active'
    assert assert_ok(learner[0].get('/api/v1/me/current-action')) == old_current
    assert assert_ok(learner[0].get('/api/v1/me/enrollments')) == old_enrollments
    other = create_submission('novice-other-'+uuid.uuid4().hex)
    other_pair = other['learner'], other['csrf']
    assert read(other_pair, task_id)['status'] == 'available'
    other_claim = claim(other_pair, task_id, published['versionId'])
    assert other_claim['assignmentId'] != claims[0]['assignmentId']
    assert other_pair[0].get('/api/v1/me/assignments/'+claims[0]['assignmentId']).status_code == 404


def test_draft_return_resubmit_approval_and_author_permissions(setup):
    staff, learner, task_id, published, _ = setup
    task = claim(learner, task_id, published['versionId'])
    assignment = task['assignmentId']
    text = '我完成了材料学习与项目分析，整理了问题背景、验证依据和改进方案，并列出后续执行步骤与验收标准。'
    assert_ok(learner[0].put(f'/api/v1/me/assignments/{assignment}/draft',
        headers={'X-CSRF-Token':learner[1], 'Idempotency-Key':str(uuid.uuid4())},
        json={'expected_revision':task['revision'],'body':text}))
    assert read(learner, task_id)['answer'] == text
    for decision in ['REQUEST_REVISION','APPROVE']:
        task = read(learner, task_id)
        submitted = assert_ok(post(learner, f'me/assignments/{assignment}/submissions',
            {'expected_revision':task['revision'],'body':text}))
        assert read(learner, task_id)['status'] == 'pending'
        with SessionLocal() as session:
            review_id = session.scalar(select(Review.id).where(Review.submission_version_id == uuid.UUID(submitted['submission_version_id'])))
        other = administrator(create_linked_reviewer('无关发布人'), ORGANIZATION_ID,'admin')
        assert other[0].get(f'/api/v1/review-admin/reviews/{review_id}').status_code == 404
        lease = assert_ok(post(staff,f'review-admin/reviews/{review_id}/claim',{'action':'acquire','expected_revision':1}))
        assert_ok(post(staff,f'review-admin/reviews/{review_id}/decision',{
            'decision':decision,'expected_revision':lease['revision'],'claim_token':lease['token'],
            'feedback':'请补充验收依据' if decision == 'REQUEST_REVISION' else '',
            'reasons':['依据或论证不足'] if decision == 'REQUEST_REVISION' else []}))
        actual = read(learner, task_id)
        assert actual['status'] == ('returned' if decision == 'REQUEST_REVISION' else 'completed')
        assert actual['feedback']['text']
    with SessionLocal() as session:
        assert session.scalar(select(func.count(SubmissionVersion.id)).join(Submission).where(Submission.assignment_id == uuid.UUID(assignment))) == 2
    assert post(learner, f'me/assignments/{assignment}/submissions',
        {'expected_revision':actual['revision'],'body':text}).status_code in {404,409}


def test_unpublished_archive_and_fixed_version(setup):
    staff, learner, task_id, published, data = setup
    task = claim(learner, task_id, published['versionId'])
    assert task['archived'] is False
    other = create_submission('novice-unclaimed-'+uuid.uuid4().hex)
    other_pair = other['learner'],other['csrf']
    assert_ok(post(staff,f'review-admin/tasks/{task_id}/archive',{'expected_revision':published['revision'],'archived':True}))
    assert post(other_pair,f'me/novice/tasks/{task_id}/claim',{'version_id':published['versionId']}).status_code == 404
    assert other_pair[0].get(f'/api/v1/me/novice/tasks/{task_id}/materials/1').status_code == 404
    assert read(learner,task_id)['assignmentId'] == task['assignmentId']
    archived = next(t for t in assert_ok(learner[0].get('/api/v1/me/novice/tasks'))['items'] if t['id'] == task_id)
    assert archived['archived'] is True
    assert archived['status'] == task['status']
    assert archived['claimed'] is True
    assert task_id not in {t['id'] for t in assert_ok(other_pair[0].get('/api/v1/me/novice/tasks'))['items']}
    changed = {**data,'title':'修改后的新版任务标题'}
    saved = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{task_id}',
        headers={'X-CSRF-Token':staff[1]},json={'id':task_id,'expected_revision':published['revision']+1,'content':changed}))
    assert other_pair[0].get(f'/api/v1/me/novice/tasks/{task_id}').status_code == 404
    assert read(learner,task_id)['title'] == data['title']
    fresh = assert_ok(post(staff,f'review-admin/tasks/{task_id}/publish',{'expected_revision':saved['revision'],
        'reviewed_by':published['authorId'],'verified_material_urls':['https://example.com/material']}))
    assert read(other_pair,task_id)['title'] == changed['title']
    assert read(learner,task_id)['versionId'] == published['versionId']
    assert read(learner,task_id)['archived'] is False
    assert post(other_pair,f'me/novice/tasks/{task_id}/claim',{'version_id':published['versionId']}).status_code == 409
    assert claim(other_pair,task_id,fresh['versionId'])['title'] == changed['title']


def test_saving_update_and_creating_another_task_preserves_live_catalog(setup):
    staff, learner, task_id, published, data = setup
    claimed = claim(learner, task_id, published['versionId'])
    other = create_submission('novice-draft-visibility-'+uuid.uuid4().hex)
    other_pair = other['learner'], other['csrf']
    changed = {**data, 'title':'另一个方向的新标题', 'domain':'数据交付'}
    saved = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{task_id}',
        headers={'X-CSRF-Token':staff[1]}, json={'id':task_id,'expected_revision':published['revision'],'content':changed}))
    assert saved['status'] == 'published'
    # Draft changes do not leak to learners, and the live task stays discoverable.
    before = read(other_pair, task_id)
    assert before['title'] == data['title'] and before['category'] == data['domain']
    catalog = assert_ok(other_pair[0].get('/api/v1/me/novice/tasks'))['items']
    assert task_id in {t['id'] for t in catalog}
    assert before['versionId'] == published['versionId']
    fresh = assert_ok(post(staff, f'review-admin/tasks/{task_id}/publish',
        {'expected_revision':saved['revision'],'reviewed_by':published['authorId'],
         'verified_material_urls':['https://example.com/material']}))
    assert read(other_pair,task_id)['category'] == '数据交付'
    assert read(learner,task_id)['versionId'] == claimed['versionId']
    # Copy/new task gets its own ID, can coexist with the updated original, and starts unpublished.
    new_id = str(uuid.uuid4())
    copied = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{new_id}',
        headers={'X-CSRF-Token':staff[1]}, json={'id':new_id,'expected_revision':0,'content':changed}))
    assert copied['status']=='draft'
    assert other_pair[0].get(f'/api/v1/me/novice/tasks/{new_id}').status_code==404
    assert read(other_pair,task_id)['versionId']==fresh['versionId']
    assert_ok(post(staff,f'review-admin/tasks/{new_id}/publish',{'expected_revision':copied['revision'],
        'reviewed_by':published['authorId'],'verified_material_urls':['https://example.com/material']}))
    items=assert_ok(other_pair[0].get('/api/v1/me/novice/tasks'))['items']
    assert {task_id,new_id}<={item['id'] for item in items}


def test_novice_reading_only_mode_requires_all_materials_and_credits_wallet(setup):
    staff, learner, _, published, data = setup
    reading_id = str(uuid.uuid4())
    reading_data = {**data, 'title': '新手村只读材料任务', 'completionMode': 'learning',
                    'rewardRulesVersion': 4, 'xp': 80, 'badges': [{'id': 'project', 'weight': 100}]}
    no_mat = {**reading_data, 'materials': []}
    empty_draft = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{reading_id}',
        headers={'X-CSRF-Token': staff[1]}, json={'id': reading_id, 'expected_revision': 0, 'content': no_mat}))
    assert post(staff, f'review-admin/tasks/{reading_id}/publish',
        {'expected_revision': empty_draft['revision'], 'reviewed_by': published['authorId'],
         'verified_material_urls': []}).status_code == 422

    saved = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{reading_id}',
        headers={'X-CSRF-Token': staff[1]},
        json={'id': reading_id, 'expected_revision': empty_draft['revision'], 'content': reading_data}))
    live = assert_ok(post(staff, f'review-admin/tasks/{reading_id}/publish',
        {'expected_revision': saved['revision'], 'reviewed_by': published['authorId'],
         'verified_material_urls': ['https://example.com/material']}))
    before_wallet = assert_ok(learner[0].get('/api/v1/me/novice/tasks'))['wallet']
    claimed = claim(learner, reading_id, live['versionId'])
    assert claimed['completionMode'] == 'learning'
    assert claimed['review'] == '只完成材料阅读'
    assert claimed['openedMaterials'] == []
    # Raw text submission is rejected for reading-only tasks.
    assert post(learner, f"me/assignments/{claimed['assignmentId']}/submissions",
        {'expected_revision': claimed['revision'], 'body': 'x' * 50}).status_code == 409
    # Cannot finish before reading all 3 materials.
    assert post(learner, f'me/novice/tasks/{reading_id}/complete-reading',
        {'expected_revision': claimed['revision']}).status_code == 409
    for idx in range(len(reading_data['materials'])):
        updated = assert_ok(post(learner, f'me/novice/tasks/{reading_id}/materials/{idx}/read', {}))
        assert idx in updated['openedMaterials']
    done = assert_ok(post(learner, f'me/novice/tasks/{reading_id}/complete-reading',
        {'expected_revision': claimed['revision']}))
    assert done['status'] == 'completed'
    after_wallet = assert_ok(learner[0].get('/api/v1/me/novice/tasks'))['wallet']
    assert after_wallet['xp'] == before_wallet['xp'] + 80
    assert after_wallet['badgeBalances']['project'] == before_wallet['badgeBalances']['project'] + 8


def test_novice_feishu_form_mode_syncs_grades_and_credits_wallet(setup):
    from types import SimpleNamespace
    from journey_api.academy_results import ingest
    from journey_api.models import ExternalIdentity
    from journey_api.review_admin_routes import directory_subject

    staff, learner, _, published, data = setup
    form_id = str(uuid.uuid4())
    form_url = 'https://zx6w57w0j34.feishu.cn/share/base/form/shrcnNoviceFormTest01'
    form_data = {**data, 'title': '新手村飞书表单任务', 'completionMode': 'form',
                 'assessmentTitle': '入职常识测试', 'assessmentUrl': form_url,
                 'materials': [], 'rewardRulesVersion': 4, 'xp': 60,
                 'badges': [{'id': 'project', 'weight': 100}]}
    saved = assert_ok(staff[0].put(f'/api/v1/review-admin/tasks/{form_id}',
        headers={'X-CSRF-Token': staff[1]}, json={'id': form_id, 'expected_revision': 0, 'content': form_data}))
    live = assert_ok(post(staff, f'review-admin/tasks/{form_id}/publish',
        {'expected_revision': saved['revision'], 'reviewed_by': published['authorId'],
         'verified_material_urls': [form_url]}))
    before_wallet = assert_ok(learner[0].get('/api/v1/me/novice/tasks'))['wallet']
    claimed = claim(learner, form_id, live['versionId'])
    assert claimed['completionMode'] == 'form'
    assert claimed['review'] == '写表单'
    assert claimed['assessmentUrl'] == form_url
    assert claimed['assessmentTitle'] == '入职常识测试'

    open_id = 'ou_' + uuid.uuid4().hex[:24]
    with SessionLocal.begin() as db:
        learner_uid = db.scalar(select(Enrollment.learner_id).join(Assignment,
            Assignment.enrollment_id == Enrollment.id).where(Assignment.id == uuid.UUID(claimed['assignmentId'])))
        existing_feishu = db.scalar(select(ExternalIdentity).where(
            ExternalIdentity.organization_id == ORGANIZATION_ID,
            ExternalIdentity.user_id == learner_uid,
            ExternalIdentity.provider == 'FEISHU',
            ExternalIdentity.revoked_at.is_(None)))
        if existing_feishu:
            open_id = existing_feishu.subject.split(':', 1)[-1]
        else:
            db.add(ExternalIdentity(id=uuid.uuid4(), organization_id=ORGANIZATION_ID, user_id=learner_uid,
                provider='FEISHU', subject=directory_subject(open_id)))

    settings = SimpleNamespace(feishu_learner_organization_id=ORGANIZATION_ID)
    form_map = {'shrcnNoviceFormTest01': '新员工入职常识套题'}
    failed_record = {'record_id': 'recNoviceFail01', 'fields': {
        '套题': '新员工入职常识套题', '提交人': [{'id': open_id}],
        '结果': '不及格', '总分': 45, '提交时间': 1_893_456_000_000,
    }}
    with SessionLocal() as db:
        res1 = ingest(db, settings, [failed_record], form_quiz_sets=form_map)
    assert res1['updated'] == 1
    after_fail = read(learner, form_id)
    assert after_fail['status'] == 'returned'
    assert after_fail['feishuResult']['result'] == '不及格'
    assert after_fail['feishuResult']['score'] == 45
    assert assert_ok(learner[0].get('/api/v1/me/novice/tasks'))['wallet']['xp'] == before_wallet['xp']

    passed_record = {'record_id': 'recNovicePass02', 'fields': {
        '套题': '新员工入职常识套题', '提交人': [{'id': open_id}],
        '结果': '及格', '总分': 95, '提交时间': 1_893_456_060_000,
    }}
    with SessionLocal() as db:
        res2 = ingest(db, settings, [passed_record], form_quiz_sets=form_map)
    assert res2['updated'] == 1
    after_pass = read(learner, form_id)
    assert after_pass['status'] == 'completed'
    assert after_pass['feishuResult']['result'] == '及格'
    assert after_pass['feishuResult']['score'] == 95
    after_wallet = assert_ok(learner[0].get('/api/v1/me/novice/tasks'))['wallet']
    assert after_wallet['xp'] == before_wallet['xp'] + 60
    assert after_wallet['badgeBalances']['project'] == before_wallet['badgeBalances']['project'] + 6
