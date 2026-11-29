import io

from PIL import Image

from jma_bosai_mcp import nowcast, server
from jma_bosai_mcp.nowcast import LEVELS, classify, format_nowcast, frames, pixel_level, tile_pixel


def test_tile_pixel_known_point():
    # 名古屋駅付近 (35.1709, 136.8815) は z=10 でタイル (901, 405)
    x, y, px, py = tile_pixel(35.1709, 136.8815)
    assert (x, y) == (901, 405)
    assert 0 <= px < 256 and 0 <= py < 256


def test_classify_legend_and_tile_palette():
    assert classify((0, 0, 0, 0)) is None
    assert classify((255, 255, 255, 0)) is None
    assert classify((242, 242, 255, 255)).label == "0〜1mm/h"
    # タイルの黄色は 250,245,0（凡例は 255,245,0）→ 最も近い色で 20〜30
    assert classify((250, 245, 0, 255)).label == "20〜30mm/h（強い雨）"
    assert classify((180, 0, 104, 255)).label == "80mm/h以上（猛烈な雨）"


def _png(color, at=(10, 20)):
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    im.putpixel(at, color)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_pixel_level():
    png = _png((0, 65, 255, 255))
    assert pixel_level(png, 10, 20).term == "やや強い雨"
    assert pixel_level(png, 11, 20) is None


def _tt(base, valids):
    return [{"basetime": base, "validtime": v, "elements": ["hrpns", "hrpns_nd"]} for v in valids]


def test_frames_uses_latest_basetime():
    n1 = _tt("20261129012000", ["20261129012000"]) + _tt("20261129011500", ["20261129011500"])
    n2 = _tt("20261129012000", ["20261129013000", "20261129012500"]) + _tt("20261129011500", ["20261129012000"])
    assert frames(n1, n2) == [
        ("20261129012000", "20261129012000"),
        ("20261129012000", "20261129012500"),
        ("20261129012000", "20261129013000"),
    ]


def _rows(levels):
    # 01:20Z = 10:20 JST から 5 分刻み
    return [(f"2026112901{20 + 5 * i:02d}00" if 20 + 5 * i < 60 else f"2026112902{20 + 5 * i - 60:02d}00", lv)
            for i, lv in enumerate(levels)]


def test_format_no_rain():
    text = format_nowcast(_rows([None] * 13))
    assert "10:20（実況）: 降水なし" in text
    assert "11:20（60分後）" in text
    assert "10:25" not in text  # 10分間隔表示
    assert "60分先まで降水なしの見込み" in text


def test_format_rain_starts_later():
    lv = [None] * 13
    lv[3] = LEVELS[1]  # 15分後（表示間隔外でもまとめには出る）
    lv[6] = LEVELS[4]
    text = format_nowcast(_rows(lv))
    assert "10:35 ごろから降り出す見込み" in text
    assert "最大 20〜30mm/h（強い雨）（10:50）" in text


def test_tool_needs_location(monkeypatch):
    monkeypatch.delenv("HOME_LAT", raising=False)
    monkeypatch.delenv("HOME_LON", raising=False)
    assert "HOME_LAT" in server.get_rain_nowcast()
    assert "範囲外" in server.get_rain_nowcast(lat=51.5, lon=-0.1)


def test_tool_end_to_end_with_fakes(monkeypatch):
    base = "20261129012000"
    n1 = _tt(base, [base])
    n2 = _tt(base, ["20261129012500"])
    monkeypatch.setattr(server, "fetch_json", lambda url, ttl=0: n1 if "N1" in url else n2)
    x, y, px, py = tile_pixel(35.0, 137.0)
    monkeypatch.setattr(server, "fetch_bytes", lambda url, ttl=0: _png((160, 210, 255, 255), (px, py)))
    text = server.get_rain_nowcast(35.0, 137.0, step_minutes=5)
    assert "10:20（実況）: 1〜5mm/h" in text and "現在降っています" in text
    assert text.endswith("出典: 気象庁")
