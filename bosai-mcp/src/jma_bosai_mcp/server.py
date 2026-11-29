"""MCP サーバー本体（stdio）。各ツールの実装は次のステップで追加する。"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from .http import FetchError

ATTRIBUTION = "出典: 気象庁"

mcp = MCPServer("jma-bosai")


def _unavailable(e: Exception) -> str:
    return f"取得できませんでした（{e}）。\n{ATTRIBUTION}"


@mcp.tool()
def get_forecast(office: str = "210000") -> str:
    """府県予報区の3日・週間予報（天気、降水確率、気温）。office は府県予報区コード（岐阜県=210000）。"""
    return _unavailable(NotImplementedError("未実装"))


@mcp.tool()
def get_warnings(city: str = "2121200") -> str:
    """市町村単位の警報・注意報（2026年の新体系: 注意報/警報/危険警報/特別警報）。city は市町村コード（土岐市=2121200）。"""
    return _unavailable(NotImplementedError("未実装"))


@mcp.tool()
def get_rain_nowcast(lat: float | None = None, lon: float | None = None) -> str:
    """地点の降水強度(mm/h)を現在〜60分先まで返す。lat/lon 省略時は環境変数 HOME_LAT/HOME_LON。"""
    return _unavailable(NotImplementedError("未実装"))


@mcp.tool()
def get_recent_quakes(limit: int = 5) -> str:
    """最近の地震（震度・震源・津波）。出典はP2P地震情報経由の気象庁発表。"""
    return _unavailable(NotImplementedError("未実装"))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
