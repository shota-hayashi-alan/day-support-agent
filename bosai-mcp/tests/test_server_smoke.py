import asyncio

from jma_bosai_mcp.server import mcp


def test_four_tools_registered():
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == {"get_forecast", "get_warnings", "get_rain_nowcast", "get_recent_quakes"}
