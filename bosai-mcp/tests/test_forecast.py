import pytest

from jma_bosai_mcp.forecast import format_forecast


def test_mino_forecast(load):
    text = format_forecast(load("forecast_210000.json"), "210010")
    assert "■ 美濃地方（気温は岐阜）" in text
    assert "11/29(日) 雨か雪 昼前 から くもり" in text
    assert "11/30(月) 晴れ / 最低3℃" in text
    assert "降水確率: 06-12時 50%" in text
    assert "■ 週間予報" in text
    # 週間予報は3日予報と重ならない日から
    week = text.split("■ 週間予報")[1]
    assert "11/29" not in week and "11/30" not in week
    assert "曇時々晴" in week  # TELOPS 201


def test_default_area_is_first(load):
    assert "■ 美濃地方" in format_forecast(load("forecast_210000.json"))


def test_hida(load):
    assert "■ 飛騨地方（気温は高山）" in format_forecast(load("forecast_210000.json"), "210020")


def test_unknown_area(load):
    with pytest.raises(KeyError):
        format_forecast(load("forecast_210000.json"), "999999")
