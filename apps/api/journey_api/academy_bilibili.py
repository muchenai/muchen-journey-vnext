"""Resolve only public HTML5 playback for a published Academy material, without user cookies."""
import json
import re
import urllib.parse
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from journey_api.academy_routes import course_row, fail
from journey_api.auth import Actor, get_company_learner_actor
from journey_api.bilibili_episodes import _http_get, resolve_bilibili_episodes
from journey_api.course_workspace_routes import lookup
from journey_api.db import get_db
from journey_api.review_admin_routes import envelope

router = APIRouter(include_in_schema=False)
_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com", "player.bilibili.com", "b23.tv"}


def video_reference(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    raw = raw.strip()
    try:
        url = urllib.parse.urlsplit(raw if "://" in raw else "https://" + raw)
        if url.scheme not in ("http", "https") or url.hostname not in _HOSTS or url.username or url.password:
            return None
    except ValueError:
        return None
    query = urllib.parse.parse_qs(url.query)
    match = re.search(r"(?:^|/)(BV[a-zA-Z0-9]{10}|av[1-9]\d{0,15})(?:/|$)", url.path)
    path_id = match[1] if match else ""
    bvid = query.get("bvid", [""])[0]
    if not re.fullmatch(r"BV[a-zA-Z0-9]{10}", bvid):
        bvid = path_id if path_id.startswith("BV") else ""
    aid = query.get("aid", [""])[0]
    if not re.fullmatch(r"[1-9]\d{0,15}", aid):
        aid = path_id[2:] if path_id.startswith("av") else ""
    if not bvid and not aid:
        return None
    page = (query.get("p") or query.get("page") or ["1"])[0]
    return bvid, "" if bvid else aid, int(page) if re.fullmatch(r"[1-9]\d{0,3}", page) else 1, query.get("cid", [""])[0]


def _cdn_url(raw):
    if not isinstance(raw, str) or len(raw) > 8192 or re.search(r"[\s\\\x00-\x1f]", raw):
        return None
    try:
        parsed = urllib.parse.urlsplit(raw)
        if (parsed.scheme in ("http", "https") and parsed.port in (None, 443)
                and not parsed.username and not parsed.password
                and re.fullmatch(r"[a-zA-Z0-9.-]+\.bilivideo\.(?:com|cn)", parsed.hostname or "")):
            return parsed._replace(scheme="https").geturl()
    except ValueError:
        pass
    return None


def public_sources(episode):
    """Use only a single complete, publicly playable MP4. Leave restricted items in the official player."""
    cid = episode.get("cid") or ""
    if not re.fullmatch(r"[1-9]\d{0,15}", cid):
        return []
    params = {"cid": cid, "fnver": 0, "fnval": 1, "qn": 64, "platform": "html5"}
    if episode.get("bvid"):
        params["bvid"] = episode["bvid"]
    elif episode.get("aid"):
        params["avid"] = episode["aid"]
    else:
        return []
    result = _http_get("https://api.bilibili.com/x/player/playurl?" + urllib.parse.urlencode(params),
                       {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}, timeout=7.0)
    if not result:
        return []
    try:
        body = json.loads(result[1])
        data = body.get("data") or {}
        parts = data.get("durl") or []
        if (body.get("code") != 0 or data.get("is_preview") or data.get("need_pay")
                or len(parts) != 1 or not str(data.get("format")).startswith("mp4")):
            return []
        item = parts[0]
        ms = int(item.get("length") or data.get("timelength") or 0)
        if ms <= 0 or ms + 2000 < episode["durationSeconds"] * 1000:
            return []
        urls = [item.get("url"), *(item.get("backup_url") or [])[:4]]
        return list(dict.fromkeys(url for raw in urls if (url := _cdn_url(raw))))
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return []


def material_reference(session, actor, scope, course_id, revision, material):
    if scope == "legacy":
        row = course_row(session, actor, course_id, public=True)
        current = row.revision
        url = row.content.get("url") if row.kind in ("link", "share") and material == "link" else None
    else:
        row = lookup(session, actor, "academy", course_id, live=True)
        current = row.live["learningRevision"]
        url = next((m.get("url") for m in row.live["materials"] if m["id"] == material
                    and m["kind"] in ("link", "document") and not m.get("assetId")), None)
    if revision != current:
        fail("课程已更新，请刷新课程页面。", 409)
    reference = video_reference(url)
    if not reference:
        fail("课程未配置此视频。", 404)
    return reference


@router.get("/api/v1/me/academy/bilibili-playback")
def playback(request: Request, scope: Literal["academy", "legacy"], courseId: UUID, revision: int,
             materialId: str = Query(min_length=1, max_length=120),
             episode: int | None = Query(default=None, ge=1, le=300),
             actor: Actor = Depends(get_company_learner_actor), session: Session = Depends(get_db)):
    bvid, aid, page, cid = material_reference(session, actor, scope, courseId, revision, materialId)
    # Release the database connection before the external metadata requests.
    session.rollback()
    playlist = resolve_bilibili_episodes(bvid, aid)
    episodes = playlist.get("episodes") if playlist else []
    if not episodes:
        return envelope(request, dict(mode="single", episodes=[], sources=[], index=page))
    if episode is not None:
        selected = next((ep for ep in episodes if ep["index"] == episode), None)
        if not selected:
            fail("该选集不属于本课程。", 404)
    else:
        selected = next((ep for ep in episodes if cid and ep["cid"] == cid), None)
        if not selected:
            if playlist["mode"] == "season":
                selected = next((ep for ep in episodes if (bvid and ep["bvid"] == bvid)
                                 or (aid and ep["aid"] == aid)), episodes[0])
            else:
                selected = next((ep for ep in episodes if ep["page"] == page), episodes[0])
    return envelope(request, dict(mode=playlist["mode"], episodes=episodes, index=selected["index"],
                                  sources=public_sources(selected)))
