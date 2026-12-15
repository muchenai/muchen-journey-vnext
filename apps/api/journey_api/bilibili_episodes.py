"""Internal server-side Bilibili episode resolver fallback (excluded from public OpenAPI schema)."""
from __future__ import annotations

import gzip
import json
import time
import urllib.parse
import urllib.request
import uuid

from fastapi import APIRouter, Depends, Query, Request

from journey_api.auth import Actor, get_actor
from journey_api.review_admin_routes import envelope

router = APIRouter(include_in_schema=False)

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_CACHE_TTL_SEC = 600.0
_BUVID_TTL_SEC = 21600.0
_MAX_CACHE = 200

_episode_cache: dict[str, tuple[float, dict]] = {}
_buvid_cache: dict[str, object] = {"cookie": "", "expires": 0.0, "spi": False}


def _clean_digits(raw: object) -> str:
    text = str(raw or "").strip()
    return text if text.isdigit() and 1 <= len(text) <= 16 and not text.startswith("0") else ""


def _clean_bvid(raw: object) -> str:
    text = str(raw or "").strip()
    return text if len(text) == 12 and text.startswith("BV") and text[2:].isalnum() else ""


def _http_get(url: str, headers: dict[str, str], timeout: float = 5.0) -> tuple[str, bytes] | None:
    req = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            final_url = resp.geturl() or url
            host = (urllib.parse.urlsplit(final_url).hostname or "").lower()
            if host != "bilibili.com" and not host.endswith(".bilibili.com"):
                return None
            body = resp.read(2_500_000)
            if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                body = gzip.decompress(body)
            return final_url, body
    except Exception:
        return None


def _get_buvid_cookie(force_spi: bool = False) -> str:
    now = time.monotonic()
    cached_cookie = str(_buvid_cache.get("cookie") or "")
    expires = float(_buvid_cache.get("expires") or 0.0)
    from_spi = bool(_buvid_cache.get("spi"))
    if cached_cookie and expires > now and (not force_spi or from_spi):
        return cached_cookie

    if force_spi:
        got = _http_get(
            "https://api.bilibili.com/x/frontend/finger/spi",
            {"Accept": "application/json", "Referer": "https://www.bilibili.com/", "User-Agent": _BROWSER_UA},
            timeout=3.5,
        )
        if got:
            try:
                payload = json.loads(got[1].decode("utf-8", errors="replace"))
                data = payload.get("data") or {}
                b3 = str(data.get("b_3") or "").strip()
                b4 = str(data.get("b_4") or "").strip()
                if b3:
                    cookie = f"buvid3={b3}; b_nut={int(time.time())}"
                    if b4:
                        cookie += f"; buvid4={b4}"
                    _buvid_cache.update(cookie=cookie, expires=now + _BUVID_TTL_SEC, spi=True)
                    return cookie
            except Exception:
                pass

    synthetic = f"buvid3={str(uuid.uuid4()).upper()}infoc; b_nut={int(time.time())}"
    _buvid_cache.update(cookie=synthetic, expires=now + _BUVID_TTL_SEC, spi=False)
    return synthetic


def _extract_from_view(data: dict, fallback_bvid: str, fallback_aid: str) -> dict | None:
    canonical_bvid = _clean_bvid(data.get("bvid")) or fallback_bvid
    canonical_aid = _clean_digits(data.get("aid")) or fallback_aid
    video_title = str(data.get("title") or "").strip()[:200]
    raw_pages = data.get("pages") if isinstance(data.get("pages"), list) else []
    ugc_season = data.get("ugc_season") if isinstance(data.get("ugc_season"), dict) else None

    mode = "single"
    episodes: list[dict] = []

    if len(raw_pages) > 1:
        mode = "pages"
        for idx, item in enumerate(raw_pages[:300]):
            row = item if isinstance(item, dict) else {}
            page_no = row.get("page") if isinstance(row.get("page"), int) and row.get("page") > 0 else idx + 1
            episodes.append({
                "index": idx + 1,
                "page": page_no,
                "bvid": canonical_bvid,
                "aid": canonical_aid,
                "cid": _clean_digits(row.get("cid")),
                "title": str(row.get("part") or "").strip()[:200] or f"第 {page_no} 集",
                "durationSeconds": max(0, int(row.get("duration") or 0)),
            })
    elif ugc_season and isinstance(ugc_season.get("sections"), list):
        season_raw: list[dict] = []
        for sec in ugc_season["sections"]:
            if isinstance(sec, dict) and isinstance(sec.get("episodes"), list):
                for ep in sec["episodes"]:
                    if isinstance(ep, dict):
                        season_raw.append(ep)
        if len(season_raw) > 1:
            mode = "season"
            for idx, ep in enumerate(season_raw[:300]):
                ep_bvid = _clean_bvid(ep.get("bvid"))
                ep_aid = _clean_digits(ep.get("aid"))
                if not ep_bvid and not ep_aid:
                    continue
                arc = ep.get("arc") if isinstance(ep.get("arc"), dict) else {}
                page_obj = ep.get("page") if isinstance(ep.get("page"), dict) else {}
                dur = arc.get("duration") if arc.get("duration") is not None else page_obj.get("duration")
                episodes.append({
                    "index": len(episodes) + 1,
                    "page": 1,
                    "bvid": ep_bvid,
                    "aid": ep_aid,
                    "cid": _clean_digits(ep.get("cid")),
                    "title": str(ep.get("title") or "").strip()[:200] or f"第 {idx + 1} 集",
                    "durationSeconds": max(0, int(dur or 0)),
                })

    if not episodes and len(raw_pages) == 1:
        first = raw_pages[0] if isinstance(raw_pages[0], dict) else {}
        episodes = [{
            "index": 1,
            "page": 1,
            "bvid": canonical_bvid,
            "aid": canonical_aid,
            "cid": _clean_digits(first.get("cid")),
            "title": str(first.get("part") or video_title).strip()[:200] or "第 1 集",
            "durationSeconds": max(0, int(first.get("duration") or 0)),
        }]

    return {"title": video_title, "mode": mode, "episodes": episodes} if episodes else None


def _extract_initial_state(html: str) -> dict | None:
    marker = "window.__INITIAL_STATE__="
    start = html.find(marker)
    if start < 0:
        return None
    json_start = html.find("{", start + len(marker))
    if json_start < 0:
        return None
    depth = 0
    in_str = False
    escaped = False
    limit = min(len(html), json_start + 1_500_000)
    for idx in range(json_start, limit):
        ch = html[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(html[json_start : idx + 1])
                    vd = parsed.get("videoData")
                    return vd if isinstance(vd, dict) else None
                except Exception:
                    return None
    return None


def resolve_bilibili_episodes(bvid: str = "", aid: str = "") -> dict | None:
    clean_bv = _clean_bvid(bvid)
    clean_av = "" if clean_bv else _clean_digits(aid)
    if not clean_bv and not clean_av:
        return None

    cache_key = f"bvid:{clean_bv}" if clean_bv else f"aid:{clean_av}"
    now = time.monotonic()
    cached = _episode_cache.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]

    query = f"bvid={urllib.parse.quote(clean_bv)}" if clean_bv else f"aid={urllib.parse.quote(clean_av)}"
    referer = f"https://www.bilibili.com/video/{clean_bv or ('av' + clean_av)}/"

    def fetch_json(url: str, cookie: str) -> dict | None:
        got = _http_get(
            url,
            {
                "Accept": "application/json",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Cookie": cookie,
                "Referer": referer,
                "User-Agent": _BROWSER_UA,
            },
        )
        if not got:
            return None
        try:
            obj = json.loads(got[1].decode("utf-8", errors="replace"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    resolved: dict | None = None
    view1 = fetch_json(f"https://api.bilibili.com/x/web-interface/view?{query}", _get_buvid_cookie(False))
    if view1 and view1.get("code") == 0 and isinstance(view1.get("data"), dict):
        resolved = _extract_from_view(view1["data"], clean_bv, clean_av)

    if not resolved:
        spi_cookie = _get_buvid_cookie(True)
        detail = fetch_json(f"https://api.bilibili.com/x/web-interface/view/detail?{query}", spi_cookie)
        if detail and detail.get("code") == 0 and isinstance((detail.get("data") or {}).get("View"), dict):
            resolved = _extract_from_view(detail["data"]["View"], clean_bv, clean_av)

        single_fallback: dict | None = None
        if not resolved:
            pl = fetch_json(f"https://api.bilibili.com/x/player/pagelist?{query}", spi_cookie)
            if pl and pl.get("code") == 0 and isinstance(pl.get("data"), list) and pl["data"]:
                eps = []
                for idx, item in enumerate(pl["data"][:300]):
                    row = item if isinstance(item, dict) else {}
                    pno = row.get("page") if isinstance(row.get("page"), int) and row.get("page") > 0 else idx + 1
                    eps.append({
                        "index": idx + 1,
                        "page": pno,
                        "bvid": clean_bv,
                        "aid": clean_av,
                        "cid": _clean_digits(row.get("cid")),
                        "title": str(row.get("part") or "").strip()[:200] or f"第 {pno} 集",
                        "durationSeconds": max(0, int(row.get("duration") or 0)),
                    })
                candidate = {"title": eps[0]["title"], "mode": "pages" if len(eps) > 1 else "single", "episodes": eps}
                if len(eps) > 1:
                    resolved = candidate
                else:
                    single_fallback = candidate

        if not resolved:
            video_seg = clean_bv or f"av{clean_av}"
            got_html = _http_get(
                f"https://www.bilibili.com/video/{urllib.parse.quote(video_seg)}/",
                {
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Encoding": "gzip",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                    "Cookie": spi_cookie,
                    "Referer": "https://www.bilibili.com/",
                    "User-Agent": _BROWSER_UA,
                },
                timeout=5.5,
            )
            if got_html:
                vd = _extract_initial_state(got_html[1].decode("utf-8", errors="replace"))
                if vd:
                    resolved = _extract_from_view(vd, clean_bv, clean_av)

        if not resolved:
            resolved = single_fallback

    if resolved and resolved.get("episodes"):
        if len(_episode_cache) >= _MAX_CACHE:
            _episode_cache.pop(next(iter(_episode_cache)), None)
        _episode_cache[cache_key] = (now + _CACHE_TTL_SEC, resolved)
    return resolved


@router.get("/api/v1/internal/bilibili-episodes")
def get_internal_bilibili_episodes(
    request: Request,
    bvid: str = Query(default="", max_length=20),
    aid: str = Query(default="", max_length=20),
    _actor: Actor = Depends(get_actor),
):
    resolved = resolve_bilibili_episodes(bvid=bvid, aid=aid)
    return envelope(request, resolved or {"title": "", "mode": "single", "episodes": []})
