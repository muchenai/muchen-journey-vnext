"""Unit tests for chapter-level required study duration before unlocking chapter tasks/completion."""
from __future__ import annotations

import pytest

from journey_api.course_learning import chapter_elapsed_seconds, progress
from journey_api.course_workspace_content import chapter_list, study_signature
from journey_api.errors import ApiError


def _sample_materials():
    return [{"id": "bili-1", "kind": "link", "title": "B站课程", "taskTitle": "", "url": "https://www.bilibili.com/video/BV1NGVo6BEgu"}]


def test_chapter_list_preserves_legacy_signature_when_zero_and_records_positive_required_seconds():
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
    assert sig_thirty != sig_without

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
