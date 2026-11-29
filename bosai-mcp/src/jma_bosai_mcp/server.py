"""MCP サーバー本体（stdio）。"""
from __future__ import annotations

import os

from mcp.server.mcpserver import MCPServer

from . import forecast, nowcast, quakes, warnings
from .http import FetchError, fetch_bytes, fetch_json

ATTRIBUTION = "出典: 気象庁"

mcp = MCPServer("jma-bosai")


def _unavailable(what: str, e: object) -> str:
    return f"{what}を取得できませんでした（{e}）。推測値は返しません。\n{ATTRIBUTION}"


# bosai JSON は非公式なので、構造が変わったときの KeyError 等もまとめて「取得できない」にする
_PARSE_ERRORS = (FetchError, KeyError, IndexError, TypeError, ValueError)


@mcp.tool()
def get_forecast(office: str = "210000", area: str | None = None) -> str:
    """府県予報区の3日・週間予報（天気、降水確率、気温）。

    office: 府県予報区コード（岐阜県=210000）。
    area: 一次細分区域コード（美濃地方=210010、飛騨地方=210020）。省略時は先頭の区域。
    """
    try:
        data = fetch_json(forecast.URL.format(office=office), ttl=300)
        text = forecast.format_forecast(data, area)
    except _PARSE_ERRORS as e:
        return _unavailable("天気予報", e)
    return f"{text}\n{ATTRIBUTION}"


@mcp.tool()
def get_warnings(city: str = "2121200") -> str:
    """市町村単位の警報・注意報（2026年の新体系: 注意報/警報/危険警報/特別警報）。city は市町村コード（土岐市=2121200）。"""
    try:
        area = fetch_json(warnings.AREA_URL, ttl=86400)
        office, name = warnings.office_of(city, area)
        reports = fetch_json(warnings.URL.format(office=office), ttl=120)
        ws, latest = warnings.active_for(reports, city)
        text = warnings.format_warnings(name, ws, latest)
    except _PARSE_ERRORS as e:
        return _unavailable("警報・注意報", e)
    return f"{text}\n{ATTRIBUTION}"


@mcp.tool()
def get_rain_nowcast(lat: float | None = None, lon: float | None = None, step_minutes: int = 10) -> str:
    """地点の降水強度(mm/h)を現在〜60分先まで返す（高解像度降水ナウキャスト）。

    lat/lon 省略時は環境変数 HOME_LAT / HOME_LON。step_minutes は表示間隔（5 か 10 など）。
    """
    if lat is None or lon is None:
        try:
            lat, lon = float(os.environ["HOME_LAT"]), float(os.environ["HOME_LON"])
        except (KeyError, ValueError):
            return "地点が指定されていません。lat/lon を渡すか、環境変数 HOME_LAT / HOME_LON を設定してください。"
    if not (20 <= lat <= 46 and 122 <= lon <= 154):
        return f"日本の範囲外の地点です（lat={lat}, lon={lon}）。"
    try:
        n1 = fetch_json(nowcast.TIMES_N1, ttl=60)
        n2 = fetch_json(nowcast.TIMES_N2, ttl=60)
        tx, ty, px, py = nowcast.tile_pixel(lat, lon)
        rows = []
        for base, valid in nowcast.frames(n1, n2):
            url = nowcast.TILE.format(basetime=base, validtime=valid, z=nowcast.ZOOM, x=tx, y=ty)
            rows.append((valid, nowcast.pixel_level(fetch_bytes(url, ttl=600), px, py)))
        text = nowcast.format_nowcast(rows, max(5, step_minutes))
    except (*_PARSE_ERRORS, OSError) as e:  # OSError: PNG が壊れている等
        return _unavailable("雨雲の情報", e)
    return f"{text}\n{ATTRIBUTION}"


@mcp.tool()
def get_recent_quakes(limit: int = 5) -> str:
    """最近の地震（発生時刻・震源・規模・最大震度・津波）。P2P地震情報が使えないときは気象庁の地震一覧で代替。"""
    limit = max(1, min(limit, 20))
    try:
        # 同じ地震の続報が複数あるので多めに取ってまとめる
        items = fetch_json(quakes.P2P_URL.format(limit=min(limit * 4, 100)), ttl=60)
        return f"{quakes.format_p2p(items, limit)}\n出典: 気象庁（P2P地震情報経由）"
    except _PARSE_ERRORS as p2p_err:
        try:
            items = fetch_json(quakes.JMA_URL, ttl=60)
            text = quakes.format_jma_list(items, limit)
        except _PARSE_ERRORS as e:
            return _unavailable("地震情報", f"P2P: {p2p_err} / 気象庁: {e}")
        return f"{text}\n{ATTRIBUTION}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
