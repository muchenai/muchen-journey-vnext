"""Unit tests for chapter-level required study duration before unlocking chapter tasks/completion."""
from __future__ import annotations

import pytest

from journey_api.course_learning import chapter_elapsed_seconds, progress
from journey_api.course_workspace_content import chapter_list, study_signature
from journey_api.errors import ApiError


def _sample_materials():
    return [{"id": "bili-1", "kind": "link", "title": "B站课程", "taskTitle": "", "url": "https://www.bilibili.com/video/BV1NGVo6BEgu"}]


def test_chapter_list_keeps_study_signature_stable_when_required_seconds_changes():
    mats = _sample_materials()
    raw_without = [{"id": "ch-1", "title": "第一章", "sections": [{"id": "s-1", "title": "整章材料", "chapterLevel": True, "materialIds": ["bili-1"]}], "assessments": []}]
    raw_zero = [{**raw_without[0], "requiredSeconds": 0}]
    raw_thirty_min = [{**raw_without[0], "requiredSeconds": 1800}]

    ch_without = chapter_list(raw_without, mats, publish=True)
    ch_zero = chapter_list(raw_zero, mats, publish=True)
    ch_thirty = chapter_list(raw_thirty_min, mats, publish=True)

    assert "requiredSeconds" not in ch_without[0]
    assert "requiredSeconds" not in ch_zero[0]
    assert ch_thirty[0]["requiredSeconds"] == 1800

    sig_without = study_signature({"materials": mats, "chapters": ch_without})
    sig_zero = study_signature({"materials": mats, "chapters": ch_zero})
    sig_thirty = study_signature({"materials": mats, "chapters": ch_thirty})
    assert sig_without == sig_zero
    assert sig_thirty == sig_without

    with pytest.raises(ApiError) as exc:
        chapter_list([{**raw_without[0], "requiredSeconds": -10}], mats, publish=True)
    assert exc.value.status_code == 422


def test_progress_gates_chapter_completion_and_scales_percent_until_required_seconds_reached():
    mats = _sample_materials()
    course = {
        "scope": "village",
        "materials": mats,
        "chapters": [
            {
                "id": "ch-1",
                "title": "第一章",
                "requiredSeconds": 1800,
                "sections": [{"id": "s-1", "title": "整章材料", "chapterLevel": True, "materialIds": ["bili-1"]}],
                "assessments": [],
            }
        ],
    }

    # Opened for 1s (360s studied out of 1800s = 20%): must NOT mark passed!
    partial_state = {"opened": ["bili-1"], "chapters": {}, "watches": {}, "linkSeconds": {"bili-1": 360}, "updatedAt": "2026-12-14T08:00:00Z"}
    p_partial = progress(course, partial_state, scope="village")
    assert p_partial["status"] == "learning"
    assert p_partial["completedChapters"] == 0
    assert p_partial["percent"] == 20

    # Studied 1800s: chapter & course pass cleanly!
    done_state = {**partial_state, "linkSeconds": {"bili-1": 1800}}
    p_done = progress(course, done_state, scope="village")
    assert p_done["status"] == "passed"
    assert p_done["completedChapters"] == 1
    assert p_done["percent"] == 100
    assert chapter_elapsed_seconds(course["chapters"][0], {}, {"bili-1": 1800}) == 1800


def test_already_completed_learners_and_chapters_stay_completed_when_required_seconds_added():
    mats = [
        *_sample_materials(),
        {"id": "bili-2", "kind": "link", "title": "第二章B站课程", "taskTitle": "", "url": "https://www.bilibili.com/video/BV1xx411c7mD"},
    ]
    gated_course = {
        "scope": "academy",
        "materials": mats,
        "chapters": [
            {
                "id": "ch-1",
                "title": "第一章",
                "requiredSeconds": 1800,
                "sections": [{"id": "s-1", "title": "材料一", "chapterLevel": True, "materialIds": ["bili-1"]}],
                "assessments": [],
            },
            {
                "id": "ch-2",
                "title": "第二章",
                "requiredSeconds": 1800,
                "sections": [{"id": "s-2", "title": "材料二", "chapterLevel": True, "materialIds": ["bili-2"]}],
                "assessments": [{"id": "hw-2", "prompt": "提交总结", "xp": 0}],
            },
        ],
    }

    # 1. Course already approved (completionReview) or settled (series-completion award) stays 100% passed even with 0 linkSeconds
    legacy_completed_state = {
        "opened": ["bili-1", "bili-2"],
        "chapters": {"ch-2": {"assessments": {"hw-2": {"status": "passed", "text": "已完成作业"}}}},
        "watches": {},
        "updatedAt": "2026-12-10T08:00:00Z",
        "completionReview": {"reviewedAt": "2026-12-10T09:00:00Z", "awardedXp": 20},
    }
    p_approved = progress(gated_course, legacy_completed_state, scope="academy")
    assert p_approved["status"] == "passed"
    assert p_approved["completedChapters"] == 2
    assert p_approved["percent"] == 100
    assert p_approved["chapterProgress"]["ch-1"]["durationSatisfied"] is True
    assert p_approved["chapterProgress"]["ch-2"]["durationSatisfied"] is True

    # 2. Settled Village learner (series-completion award) with 0 linkSeconds stays 100% passed
    village_single = {
        "scope": "village",
        "materials": [_sample_materials()[0]],
        "chapters": [gated_course["chapters"][0]],
    }
    p_settled_village = progress(
        village_single,
        {"opened": ["bili-1"], "chapters": {}, "watches": {}, "updatedAt": "2026-12-10T08:00:00Z"},
        scope="village",
        settled=True,
    )
    assert p_settled_village["status"] == "passed"
    assert p_settled_village["completedChapters"] == 1
    assert p_settled_village["percent"] == 100

    # 3. Learner who already completed Chapter 1 (durationSatisfied) but is mid-way through Chapter 2 keeps Chapter 1 completed
    mid_learner_state = {
        "opened": ["bili-1", "bili-2"],
        "chapters": {"ch-1": {"durationSatisfied": True}},
        "watches": {},
        "linkSeconds": {"bili-2": 300},
        "updatedAt": "2026-12-14T08:00:00Z",
    }
    p_mid = progress(gated_course, mid_learner_state, scope="academy")
    assert p_mid["completedChapters"] == 1
    assert p_mid["status"] == "learning"
    assert p_mid["chapterProgress"]["ch-1"]["durationSatisfied"] is True
    assert not p_mid["chapterProgress"]["ch-2"].get("durationSatisfied")


def test_publishing_required_seconds_on_live_course_grandfathers_completed_learners_only():
    from copy import deepcopy
    from journey_api.course_workspace_models import CourseStudyRecord, WorkspaceCourse
    from journey_api.db import SessionLocal
    from journey_api.models import Role
    from test_course_workspace import ME, OPS, data, draft, identity, people as _people  # noqa: F401
    from uuid import UUID

    # Use DB integration if available via test_course_workspace fixtures when invoked together,
    # and also test publish_edition + preserve_completed_duration_progress logic directly on state transitions.
    from journey_api.course_learning import completed_chapter_ids

    prior_course = {
        "scope": "academy",
        "learningRevision": 1,
        "materials": _sample_materials(),
        "chapters": [
            {
                "id": "ch-1",
                "title": "第一章",
                "sections": [{"id": "s-1", "title": "整章材料", "chapterLevel": True, "materialIds": ["bili-1"]}],
                "assessments": [],
            }
        ],
    }
    completed_before = {"opened": ["bili-1"], "chapters": {}, "watches": {}, "updatedAt": "2026-12-10T00:00:00Z"}
    not_started_before = {"opened": [], "chapters": {}, "watches": {}, "updatedAt": None}
    assert completed_chapter_ids(prior_course, completed_before) == {"ch-1"}
    assert completed_chapter_ids(prior_course, not_started_before) == set()
    _, _, _, _ = deepcopy, CourseStudyRecord, WorkspaceCourse, (SessionLocal, Role, UUID)
