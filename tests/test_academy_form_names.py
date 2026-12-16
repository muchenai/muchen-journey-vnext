"""Validate form names through course editing, approval and independent homework publishing."""
from copy import deepcopy
from uuid import UUID

import pytest

from journey_api.course_workspace_models import WorkspaceCourse
from journey_api.db import SessionLocal
from test_academy_homework import LEARNER, STAFF, work_for
from test_academy_results import configure, form_links, source, sync
from test_course_completion_reviews import publish_course
from test_course_workspace import ME, OPS, data, draft, people


def course_with(*tasks, title="表单练习"):
    course = draft(title=title)
    course["chapters"][0]["assessments"] = list(tasks)
    return course


def save(client, course, intent="publish"):
    return client.post(OPS, json=dict(action="saveCourse", course=course, intent=intent))


@pytest.mark.parametrize("ordinary", [False, True])
@pytest.mark.parametrize("url,kind", [
    ("https://zx6w57w0j34.feishu.cn/share/base/form/shrcnPractice01?from=share", None),
    ("https://training.larksuite.com/share/base/form/shrcnPractice02", "link"),
    ("https://example.test/exam", "form"),
])
def test_unnamed_forms_can_be_drafted_but_not_published_or_sent_for_review(people, ordinary, url, kind):
    owner, teacher, learner, _ = people
    client = teacher if ordinary else owner
    task = dict(id="q", prompt="完成测验", links=[url], linkTitles={url: "　 "}, feishuQuizSet="不能代替材料名")
    if kind:
        task["linkKinds"] = {url: kind}
    [saved] = data(save(client, course_with(task), "draft"))["courses"]
    assert saved["status"] == "draft"
    assert not saved["chapters"][0]["assessments"][0].get("feishuQuizSet")
    result = save(client, saved)
    assert result.status_code == 422 and "材料名" in result.text
    assert not data(learner.get(ME))["courses"]
    saved["chapters"][0]["assessments"][0]["linkTitles"] = {url: " 表单练习 "}
    [submitted] = data(save(client, saved))["courses"]
    assert submitted["status"] == ("pending" if ordinary else "published")
    assert submitted["chapters"][0]["assessments"][0]["linkTitles"] == {url: "表单练习"}


@pytest.mark.parametrize("same_task", [False, True])
def test_course_rejects_repeated_names_even_on_distinct_links(people, same_task):
    owner, _, _, _ = people
    first = dict(id="one", **form_links("重复套题"))
    second = dict(id="two", **form_links("  重复套题", "shrcnAnother"))
    if same_task:
        first["links"].extend(second["links"])
        first["linkTitles"].update(second["linkTitles"])
        first["linkKinds"].update(second["linkKinds"])
        course = course_with(first)
    else:
        course = course_with(first, second)
    [saved] = data(save(owner, course, "draft"))["courses"]
    result = save(owner, saved)
    assert result.status_code == 409 and "重复套题" in result.text


def test_approval_rechecks_names_after_another_course_goes_live(people):
    owner, teacher, learner, _ = people
    pending = course_with(dict(id="q", **form_links()))
    [submitted] = data(save(teacher, pending))["courses"]
    assert submitted["status"] == "pending"
    other = course_with(dict(id="other", **form_links(token="shrcnSecond")), title="第二门课")
    saved = data(save(owner, other))["courses"]
    live = next(c for c in saved if c["title"] == other["title"])
    approval = dict(action="reviewCourse", id=submitted["id"], revision=submitted["revision"], decision="approve")
    result = owner.post(OPS, json=approval)
    assert result.status_code == 409 and "测试套题" in result.text
    assert [c["id"] for c in data(learner.get(ME))["courses"]] == [live["id"]]
    data(owner.post(OPS, json=dict(action="unpublish", id=live["id"], revision=live["revision"])))
    data(owner.post(OPS, json=approval))
    assert [c["id"] for c in data(learner.get(ME))["courses"]] == [submitted["id"]]


def test_approval_rejects_a_legacy_pending_form_with_no_name(people):
    owner, teacher, _, _ = people
    [submitted] = data(save(teacher, course_with(dict(id="q", **form_links()))))["courses"]
    with SessionLocal.begin() as db:
        row = db.get(WorkspaceCourse, UUID(submitted["id"]))
        content = deepcopy(row.draft)
        task = content["chapters"][0]["assessments"][0]
        task.pop("linkTitles")
        task["feishuQuizSet"] = "历史绑定"
        row.draft = content
    review = dict(action="reviewCourse", id=submitted["id"], revision=submitted["revision"])
    response = owner.post(OPS, json=dict(review, decision="approve"))
    assert response.status_code == 422 and "材料名" in response.text
    [returned] = data(owner.post(OPS, json=dict(review, decision="return", reason="请补齐材料名")))["courses"]
    assert returned["status"] == "returned"


def test_independent_form_needs_its_own_name_and_cannot_reuse_course_name(people):
    owner, _, learner, uid = people
    settings, open_id = configure(uid)
    course = publish_course(owner, tasks=[dict(id="q", prompt="章节作业", **form_links())])
    work = work_for(course, **form_links(" ", "shrcnIndependent"))
    [saved] = data(owner.post(STAFF, json=dict(action="save", intent="draft", work=work)))["works"]
    work.update(revision=saved["revision"])
    url = work["links"][0]
    for name, status in ((" ", 422), (" 测试套题 ", 409)):
        work["linkTitles"] = {url: name}
        result = owner.post(STAFF, json=dict(action="save", intent="publish", work=work))
        assert result.status_code == status
        assert not data(learner.get(LEARNER))["works"]
    work["linkTitles"] = {url: " 独立套题 "}
    data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))
    assert sync(settings, source(open_id, quiz="独立套题"))["updated"] == 1
    [published] = data(learner.get(LEARNER))["works"]
    assert published["linkTitles"] == {url: "独立套题"} and published["submission"]["status"] == "passed"
    other = course_with(dict(id="q", **form_links("独立套题", "shrcnThird")))
    result = save(owner, other)
    assert result.status_code == 409 and "独立套题" in result.text
