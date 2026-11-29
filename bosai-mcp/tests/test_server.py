from jma_bosai_mcp import server
from jma_bosai_mcp.http import FetchError


def test_quakes_fall_back_to_jma(monkeypatch, load):
    def fake(url, ttl=0):
        if "p2pquake" in url:
            raise FetchError("down")
        return load("jma_quake_list.json")

    monkeypatch.setattr(server, "fetch_json", fake)
    text = server.get_recent_quakes(2)
    assert "気象庁の地震一覧より" in text and text.endswith("出典: 気象庁")


def test_broken_json_says_unavailable(monkeypatch):
    monkeypatch.setattr(server, "fetch_json", lambda url, ttl=0: [{"unexpected": 1}])
    text = server.get_forecast()
    assert text.startswith("天気予報を取得できませんでした")
