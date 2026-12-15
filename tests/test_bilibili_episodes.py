"""Unit tests for internal Bilibili multi-tier episode fallback resolver."""
from __future__ import annotations

import json

from journey_api import bilibili_episodes


def test_bilibili_episodes_recovers_from_cloud_risk_control_for_pages_and_season(monkeypatch):
    bilibili_episodes._episode_cache.clear()

    def fake_http_get(url: str, headers: dict[str, str], timeout: float = 5.0):
        assert "Chrome/" in headers.get("User-Agent", "")
        assert headers.get("Referer", "").startswith("https://www.bilibili.com/")
        if "/x/frontend/finger/spi" in url:
            return url, json.dumps({"code": 0, "data": {"b_3": "SPI-B3", "b_4": "SPI-B4"}}).encode()
        if "/x/web-interface/view" in url:
            return url, json.dumps({"code": -352, "message": "风控校验失败"}).encode()
        if "BV1NGVo6BEgu" in url and "/x/player/pagelist" in url:
            assert "buvid3=SPI-B3" in headers.get("Cookie", "")
            return url, json.dumps({
                "code": 0,
                "data": [
                    {"page": 1, "cid": 11, "part": "第一讲", "duration": 460},
                    {"page": 2, "cid": 12, "part": "第二讲", "duration": 360},
                ],
            }).encode()
        if "BV1WMyNzEEyE" in url and "/x/player/pagelist" in url:
            return url, json.dumps({"code": 0, "data": [{"page": 1, "cid": 21, "part": "单P", "duration": 100}]}).encode()
        if "www.bilibili.com/video/BV1WMyNzEEyE/" in url:
            state = {
                "videoData": {
                    "bvid": "BV1WMyNzEEyE",
                    "aid": 99,
                    "title": "AI合集",
                    "pages": [{"page": 1, "cid": 21, "part": "单P", "duration": 100}],
                    "ugc_season": {
                        "sections": [{
                            "episodes": [
                                {"bvid": "BV1aaaa1111A", "aid": 91, "cid": 31, "title": "合集第1集", "arc": {"duration": 120}},
                                {"bvid": "BV1WMyNzEEyE", "aid": 99, "cid": 21, "title": "合集第2集", "arc": {"duration": 240}},
                            ]
                        }]
                    },
                }
            }
            html = f"<script>window.__INITIAL_STATE__={json.dumps(state)};(function(){{}})();</script>"
            return url, html.encode()
        return None

    monkeypatch.setattr(bilibili_episodes, "_http_get", fake_http_get)

    assert bilibili_episodes.resolve_bilibili_episodes(bvid="../../bad") is None

    pages_res = bilibili_episodes.resolve_bilibili_episodes(bvid="BV1NGVo6BEgu")
    assert pages_res is not None
    assert pages_res["mode"] == "pages"
    assert len(pages_res["episodes"]) == 2
    assert pages_res["episodes"][1]["title"] == "第二讲"

    season_res = bilibili_episodes.resolve_bilibili_episodes(bvid="BV1WMyNzEEyE")
    assert season_res is not None
    assert season_res["mode"] == "season"
    assert len(season_res["episodes"]) == 2
    assert season_res["episodes"][1]["title"] == "合集第2集"
