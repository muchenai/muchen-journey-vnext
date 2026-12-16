"""Validate publisher input and resolve private asset URLs according to the viewer."""

import hashlib
import json
import math
import re
import uuid
from copy import deepcopy
from urllib.parse import urlsplit

from journey_api.academy_routes import fail, now


def identifier(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        fail("编号无效。")


def text(value, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        fail("请补全课程字段，并检查文字长度。")
    return value.strip()


def integer(value, low=0, high=1_000_000):
    if type(value) is not int or not low <= value <= high:
        fail("数量、经验或时长超出可用范围。")
    return value


def obj(value):
    if not isinstance(value, dict):
        fail("课程字段格式无效。")
    return value


def items(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        fail("列表数量无效。")
    return value


def key(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value)
        or value in ("__proto__", "constructor", "prototype", "toString", "hasOwnProperty")
    ):
        fail("章节或材料编号无效。")
    return value


def safe_url(value):
    value = text(value, 4000, True)
    try:
        url = urlsplit(value)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or re.search(r"[\s\\\x00-\x1f\x7f]", value)
        ):
            raise ValueError()
        url.port
    except ValueError:
        fail("请填写不含账号或密码的 HTTP 或 HTTPS 链接。")
    return value


def asset_ids(course):
    if not course:
        return set()
    resources = {m["assetId"] for m in [*course["materials"], course.get("cover") or {}] if m.get("assetId")}
    return resources | {file["id"] for chapter in course["chapters"] for task in chapter_assessments(chapter)
                        for file in task.get("files", [])}


def canonical_material(raw, asset_for):
    raw = obj(raw)
    result = {
        "id": key(raw.get("id")),
        "title": text(raw.get("title") or raw.get("name"), 240, True),
        "taskTitle": text(raw.get("taskTitle"), 150),
    }
    if raw.get("assetId"):
        row = asset_for(raw["assetId"])
        kind = (
            "video"
            if row.mime.startswith("video/")
            else "image" if row.mime.startswith("image/") else "document"
        )
        result.update(assetId=str(row.id), name=row.name, size=row.size, mime=row.mime)
    else:
        kind = raw.get("kind")
        if kind not in ("link", "document", "image", "video"):
            fail("材料类型无效。")
        result["url"] = safe_url(raw.get("url"))
        if kind == "link" and re.search(r"\.(?:mp4|m4v|webm|mov|ogv|ogg)(?:$|[?#])", result["url"], re.I):
            fail("请将视频直链添加为视频材料。")
    result["kind"] = kind
    if kind == "video":
        duration = raw.get("durationSeconds")
        if type(duration) not in (float, int) or not math.isfinite(duration) or not 0 < duration <= 864000:
            fail("视频时长无效，请选择可读取时长的视频。")
        result["durationSeconds"] = duration
    return result


def chapter_list(value, materials, publish, coursework_asset=None, existing_chapters=(), *, village=False):
    chapters = []
    valid = {m["id"] for m in materials}
    videos = {m["id"] for m in materials if m["kind"] == "video"}
    used, assigned = set(), set()
    prior_tasks = {(ch["id"], task["id"]): task for ch in existing_chapters for task in chapter_assessments(ch)}

    def chapter_key(value):
        code = key(value)
        if code in used:
            fail("章节或小节编号重复。")
        used.add(code)
        return code

    for raw in items(value, 100):
        ch = obj(raw)
        ch_id = chapter_key(ch.get("id"))
        sections = []
        for raw_sec in items(ch.get("sections"), 1001):
            sec = obj(raw_sec)
            ids = [key(v) for v in items(sec.get("materialIds"), 1000)]
            if len(ids) != len(set(ids)) or not set(ids) <= valid or assigned.intersection(ids):
                fail("请将每份材料归入唯一的小节。")
            assigned.update(ids)
            level = sec.get("chapterLevel") is True
            if publish and not level and not ids:
                fail("请为每个小节添加学习材料。")
            sections.append(
                dict(
                    id=chapter_key(sec.get("id")),
                    title=text(sec.get("title"), 150, True),
                    chapterLevel=level,
                    materialIds=ids,
                )
            )
        if not sections or sum(s["chapterLevel"] for s in sections) > 1:
            fail("章节的小节设置无效。")
        if publish and not any(s["materialIds"] for s in sections):
            fail("请为每章添加学习材料。")
        tasks = validate_assessments(ch, videos.intersection(mid for s in sections for mid in s["materialIds"]),
                                     publish, coursework_asset, prior_tasks, village=village)
        raw_req_seconds = ch.get("requiredSeconds", 0)
        if raw_req_seconds is None:
            raw_req_seconds = 0
        if type(raw_req_seconds) is not int or not 0 <= raw_req_seconds <= 3_600_000:
            fail("要求学习时长超出可用范围。")
        legacy = {task["id"]: task for task in tasks}
        chapter_entry = dict(
            id=ch_id,
            title=text(ch.get("title"), 150, True),
            sections=sections,
            assessments=tasks,
            exam=legacy.get("exam", {}).get("prompt", ""),
            homework=legacy.get("homework", {}).get("prompt", ""),
            homeworkXp=legacy.get("homework", {}).get("xp", 0),
        )
        if raw_req_seconds > 0:
            chapter_entry["requiredSeconds"] = raw_req_seconds
        chapters.append(chapter_entry)
    if not chapters or valid != assigned:
        fail("请设置章节，并为每份材料选择所属章节。")
    return chapters


def chapter_assessments(chapter):
    if "assessments" in chapter:
        return chapter["assessments"]
    return [
        {"id": kind, "prompt": chapter[kind], "xp": xp}
        for kind, xp in (("exam", 10), ("homework", chapter.get("homeworkXp", 0)))
        if chapter.get(kind)
    ]


def assignment_type(value):
    if value not in ("assignment", "reflection"):
        fail("请选择普通作业或心得。")
    return value


def validate_assessments(chapter, material_ids, publish, coursework_asset, prior_tasks, *, village=False):
    from journey_api.content_assets import MAX_COURSEWORK_SIZE

    rows = []
    seen = set()
    for raw in items(chapter_assessments(chapter), 40):
        item = obj(raw)
        uid = key(item.get("id"))
        if uid in seen:
            fail("同一章的作业编号不能重复。")
        seen.add(uid)
        links = [safe_url(link) for link in items(item.get("links", []), 8)]
        raw_titles = item.get("linkTitles") or {}
        if not isinstance(raw_titles, dict):
            fail("链接名称格式无效。")
        link_titles = {}
        for url in links:
            link_title = text(raw_titles.get(url), 240)
            if link_title:
                link_titles[url] = link_title
        raw_kinds = item.get("linkKinds") or {}
        if not isinstance(raw_kinds, dict):
            fail("链接类型格式无效。")
        link_kinds = {url: raw_kinds[url] for url in links if raw_kinds.get(url) in ("link", "form", "document")}
        files = []
        file_ids = set()
        size = 0
        raw_files = items(item.get("files", []), 8)
        if (links or raw_files) and coursework_asset is None:
            fail("只有 AI 学院课程的课后作业支持添加附件和链接。")
        for raw_file in raw_files:
            asset = coursework_asset(obj(raw_file).get("id"), "coursework")
            if asset.id in file_ids:
                fail("同一份作业不能重复添加相同的文件。")
            file_ids.add(asset.id)
            size += asset.size
            if size > MAX_COURSEWORK_SIZE:
                fail("每份作业的附件合计最多 4 MB。", 413)
            files.append(dict(id=str(asset.id), name=asset.name, size=asset.size))
        # Legacy settings come only from the stored question. New Academy and Village course work is chapter-wide
        # and earns experience through course completion.
        settings = prior_tasks.get((chapter["id"], uid), {}) if coursework_asset else item
        xp_value = integer(item["xp"]) if (village and "xp" in item) else integer(settings.get("xp", 0))
        row = dict(id=uid, prompt=text(item.get("prompt"), 4000, publish and not (files or links)),
                   xp=xp_value)
        if coursework_asset is not None:
            if village:
                from journey_api.academy_results import binding
                row["feishuQuizSet"] = binding(item)
            else:
                # Preserve legacy metadata without accepting a binding from the client.
                if settings.get("feishuQuizSet"):
                    row["feishuQuizSet"] = settings["feishuQuizSet"]
                row["xp"] = 0
            row["type"] = assignment_type(item.get("type", "assignment"))
            if settings.get("reviewerId"):
                row["reviewerId"] = settings["reviewerId"]
                if settings.get("reviewerName"):
                    row["reviewerName"] = settings["reviewerName"]
        if links:
            row["links"] = links
            if link_titles:
                row["linkTitles"] = link_titles
            if link_kinds:
                row["linkKinds"] = link_kinds
        if files:
            row["files"] = files
        if settings.get("materialId") and (not coursework_asset or settings["materialId"] in material_ids):
            mid = key(settings["materialId"])
            if mid not in material_ids:
                fail("作业关联的视频不在本章内。")
            row["materialId"] = mid
        rows.append(row)
    return rows


def duplicate_edition(actor, source, new_id):
    # Media is immutable. Each course independently references the same stored uploads.
    draft = {field: deepcopy(source[field]) for field in
             ("summary", "minutes", "tags", "materials", "cover", "chapters", "rewardXp") if field in source}
    for chapter in draft["chapters"]:
        chapter["assessments"] = chapter_assessments(chapter)
        chapter["homeworkXp"] = 0
        for task in chapter["assessments"]:
            task["xp"] = 0
            for field in ("materialId", "reviewerId", "reviewerName", "feishuQuizSet"):
                task.pop(field, None)
    suffix = "（副本）"
    time = now().isoformat()
    return dict(draft, id=str(new_id), scope="academy", required=False,
                title=source["title"][:150-len(suffix)].rstrip() + suffix,
                author={"id": str(actor.id), "name": actor.display_name}, status="draft", returnReason="",
                revision=1, createdAt=time, updatedAt=time)


def edition(session, actor, row, input_course, rights, publish):
    from journey_api.content_assets import require_course_asset

    v = obj(input_course)
    previous, live = row.draft or {}, row.live or {}
    permitted_assets = asset_ids(previous) | asset_ids(live)
    assets = {}

    def asset_for(value, purpose="course"):
        asset_id = identifier(value)
        cache_key = purpose, asset_id
        if cache_key not in assets:
            asset = require_course_asset(session, actor, asset_id, purposes=(purpose,))
            if asset.uploaded_by != actor.id and str(asset_id) not in permitted_assets:
                fail("只能附加本人上传或本课程已使用的文件。", 403)
            assets[cache_key] = asset
        return assets[cache_key]

    tags = [text(t, 50, True) for t in items(v.get("tags", []), 60)]
    if len(set(tags)) != len(tags) or not set(tags) <= set(rights["tags"]):
        fail("课程标签已变更，请刷新后重试。", 409)
    mats = [canonical_material(m, asset_for) for m in items(v.get("materials", []), 1000)]
    if len(set(m["id"] for m in mats)) != len(mats):
        fail("材料编号重复。")
    village = row.scope == "village"
    cover = v.get("cover")
    if cover is not None:
        cover = obj(cover)
        if set(cover) == {"assetId"} and asset_for(cover["assetId"]).mime.startswith("image/"):
            cover = {"assetId": str(identifier(cover["assetId"]))}
        elif set(cover) == {"materialId"} and any(
            m["id"] == cover["materialId"] and m["kind"] == "image" for m in mats
        ):
            cover = {"materialId": cover["materialId"]}
        else:
            fail("请选择有效的课程封面。")
    if village and type(v.get("required", True)) is not bool:
        fail("请选择必修课程或普通任务。")
    time = now().isoformat()
    result = dict(
        id=str(row.id),
        scope=row.scope,
        required=village and v.get("required", True),
        title=text(v.get("title"), 150, True),
        summary=text(v.get("summary"), 2000),
        tags=tags,
        minutes=integer(v.get("minutes"), 1, 100000),
        rewardXp=integer(v.get("rewardXp", 20)),
        cover=cover,
        chapters=chapter_list(v.get("chapters"), mats, publish, asset_for,
                              [*live.get("chapters", []), *previous.get("chapters", [])], village=village),
        materials=mats,
        author=previous.get("author", {"id": str(actor.id), "name": actor.display_name}),
        revision=previous.get("revision", 0) + 1,
        createdAt=previous.get("createdAt", time),
        updatedAt=time,
        returnReason="",
        status="draft",
    )
    if not live and previous.get("_retiredLearning"):
        result["_retiredLearning"] = previous["_retiredLearning"]
        # Old unpublished editions hashed these fields. Keep them private until republished.
        for field in ("rubric", "contentText"):
            if field in previous:
                result[field] = previous[field]
    if village:
        topic = v.get("requiredTopic", "公司通用常识")
        if topic not in ("公司文化", "公司制度", "全员通识", "公司通用常识"):
            fail("请选择有效的课程内容范围。")
        result["requiredTopic"] = topic
    if publish:
        result["status"] = "published" if rights["isSuperAdmin"] else "pending"
    return result


def study_signature(course):
    materials = {
        m["id"]: {k: v for k, v in m.items() if k not in ("taskTitle", "title")} for m in course["materials"]
    }
    chapters = {}
    for chapter in course["chapters"]:
        ids = sorted(i for section in chapter["sections"] for i in section["materialIds"])
        tasks = chapter_assessments(chapter)
        prompts = {item["id"]: item["prompt"] for item in tasks}
        # Keep the stored signature of unpublished legacy editions compatible.
        if set(prompts) <= {"exam", "homework"} and not any(item.get("materialId") for item in tasks):
            chapters[chapter["id"]] = (prompts.get("exam", ""), prompts.get("homework", ""), ids)
        else:
            chapters[chapter["id"]] = ([(item["id"], item["prompt"], item.get("materialId")) for item in tasks], ids)
        resources = [(item["id"], item.get("links", []), [f["id"] for f in item.get("files", [])])
                     for item in tasks if item.get("links") or item.get("files")]
        if resources:
            chapters[chapter["id"]] += (resources,)
        bindings = [(item["id"], item["feishuQuizSet"]) for item in tasks if item.get("feishuQuizSet")]
        if bindings:
            chapters[chapter["id"]] += (bindings,)
    return materials, chapters


def retired_learning(course, *, legacy=False):
    signature = study_signature(course)
    if legacy:
        signature += (course.get("rubric", ""), course.get("contentText", ""))
    for material in signature[0].values():
        if "durationSeconds" in material:
            material["durationSeconds"] = float(material["durationSeconds"])
    encoded = json.dumps(signature, sort_keys=True, separators=(",", ":")).encode()
    retired = {"signature": hashlib.sha256(encoded).hexdigest(), "revision": course["learningRevision"]}
    if course.get("scope") == "academy" and not legacy:
        from journey_api.course_binding_progress import learning_requirements

        # Drafts may already differ from the last live edition when it is taken down.
        retired["requirements"] = learning_requirements(course)
    return retired


def publish_edition(row, draft, *, session=None):
    prior = row.live or row.draft or {}
    retired = draft.pop("_retiredLearning", None)
    draft["learningRevision"] = draft["revision"]
    if row.scope == "academy":
        # An edition is not a new learning round. Keep files, timers, reviews and awards
        # attached to the same record, including after taking down and republishing.
        if row.live:
            draft["learningRevision"] = row.live["learningRevision"]
        elif retired:
            draft["learningRevision"] = retired["revision"]
    elif prior.get("learningRevision") and study_signature(draft) == study_signature(prior):
        draft["learningRevision"] = prior["learningRevision"]
    elif retired and any(retired_learning(draft, legacy=legacy)["signature"] == retired["signature"]
                         for legacy in (False, True)):
        draft["learningRevision"] = retired["revision"]
    draft.pop("rubric", None)
    draft.pop("contentText", None)
    if draft.get("required"):
        draft["requiredSince"] = prior.get("requiredSince") or now().isoformat()
    if session is not None and row.scope == "academy" and (row.live or retired):
        from journey_api.course_binding_progress import learning_requirements, preserve_academy_progress

        previous = learning_requirements(row.live) if row.live else retired.get("requirements")
        preserve_academy_progress(session, row, previous, draft)
    elif session is not None and row.live and prior.get("learningRevision"):
        from journey_api.course_binding_progress import preserve_completed_duration_progress

        preserve_completed_duration_progress(session, row, prior, draft)
    row.live = deepcopy(draft)


def presented(course, *, staff):
    result = deepcopy(course)
    for field in ("_retiredLearning", "rubric", "contentText"):
        result.pop(field, None)
    base = "/api/review-native/content-assets/" if staff else "/api/learner/course-assets/"
    for chapter in result["chapters"]:
        chapter["assessments"] = chapter_assessments(chapter)
        for task in chapter["assessments"]:
            if result.get("scope") in ("academy", "village"):
                task.setdefault("type", "assignment")
            for file in task.get("files", []):
                file["url"] = base + file["id"]
    for m in result["materials"]:
        if m.get("assetId"):
            m["url"] = base + m["assetId"]
    cover = result.get("cover") or {}
    image = next(
        (m for m in result["materials"] if m["kind"] == "image" and m["id"] == cover.get("materialId")), None
    )
    image = image or next((m for m in result["materials"] if m["kind"] == "image"), None)
    video = next((m for m in result["materials"] if m["kind"] == "video"), None)
    if cover.get("assetId"):
        result["coverUrl"] = base + cover["assetId"]
    elif image:
        result["coverUrl"] = image["url"]
    elif video:
        result["coverVideoUrl"] = video["url"]
    if not staff:
        result.pop("returnReason", None)
    return result
