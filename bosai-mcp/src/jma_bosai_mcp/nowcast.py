"""雨雲（高解像度降水ナウキャスト）。タイル PNG の地点ピクセルの色 → 降水強度。

- 時刻一覧: targetTimes_N1.json（実況）/ targetTimes_N2.json（予測 +5〜+60分）。時刻は UTC
- タイル: WebMercator XYZ、要素 hrpns、実在する最大ズームは 10（nowc.properties の maxNativeZoom）
- 色と強度: 気象庁ナウキャストの凡例 bosai/nowc/images/legend_jp_normal_hrpns.svg
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from PIL import Image

BASE = "https://www.jma.go.jp/bosai/jmatile/data/nowc"
TIMES_N1 = f"{BASE}/targetTimes_N1.json"
TIMES_N2 = f"{BASE}/targetTimes_N2.json"
TILE = BASE + "/{basetime}/none/{validtime}/surf/hrpns/{z}/{x}/{y}.png"
ZOOM = 10
JST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class Level:
    rgb: tuple[int, int, int]
    low: float  # mm/h 以上
    high: float | None  # mm/h 未満（None は上限なし）
    term: str  # 気象庁の「雨の強さ」の用語（10mm/h 未満は用語なし）

    @property
    def label(self) -> str:
        rng = f"{self.low:g}mm/h以上" if self.high is None else f"{self.low:g}〜{self.high:g}mm/h"
        return f"{rng}（{self.term}）" if self.term else rng


# 凡例の色（上から 80 以上 … 1 未満）
LEVELS = [
    Level((242, 242, 255), 0, 1, ""),
    Level((160, 210, 255), 1, 5, ""),
    Level((33, 140, 255), 5, 10, ""),
    Level((0, 65, 255), 10, 20, "やや強い雨"),
    Level((255, 245, 0), 20, 30, "強い雨"),
    Level((255, 153, 0), 30, 50, "激しい雨"),
    Level((255, 40, 0), 50, 80, "非常に激しい雨"),
    Level((180, 0, 104), 80, None, "猛烈な雨"),
]
NO_RAIN = None


def tile_pixel(lat: float, lon: float, z: int = ZOOM) -> tuple[int, int, int, int]:
    """緯度経度 → (タイルx, タイルy, タイル内px, タイル内py)。"""
    n = 256 * 2**z
    gx = (lon + 180.0) / 360.0 * n
    gy = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    gx, gy = int(gx), int(gy)
    return gx // 256, gy // 256, gx % 256, gy % 256


def classify(rgba: tuple[int, int, int, int]) -> Level | None:
    """透明 → None（降水なし）。それ以外は凡例で最も近い色。"""
    r, g, b, a = rgba
    if a == 0:
        return NO_RAIN
    return min(LEVELS, key=lambda lv: sum((p - q) ** 2 for p, q in zip(lv.rgb, (r, g, b))))


def pixel_level(png: bytes, px: int, py: int) -> Level | None:
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    return classify(im.getpixel((px, py)))


def frames(n1: list[dict[str, Any]], n2: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(basetime, validtime) の並び。先頭が実況、続いて予測を時刻順に。"""
    base = max(t["basetime"] for t in n2)
    if not any(t["basetime"] == base and t["validtime"] == base for t in n1):
        raise ValueError(f"実況に basetime {base} がありません")
    fc = sorted(t["validtime"] for t in n2 if t["basetime"] == base and "hrpns" in t.get("elements", []))
    return [(base, base)] + [(base, v) for v in fc]


def jst(t: str) -> datetime:
    return datetime.strptime(t, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).astimezone(JST)


def format_nowcast(rows: list[tuple[str, Level | None]], step_minutes: int = 10) -> str:
    """rows は [(validtime, Level|None)]。先頭が実況。"""
    base = jst(rows[0][0])
    out = [f"雨雲（降水ナウキャスト）{base:%m/%d %H:%M} 時点"]
    for i, (vt, lv) in enumerate(rows):
        t = jst(vt)
        mins = int((t - base).total_seconds() // 60)
        if i and mins % step_minutes:
            continue
        tag = "実況" if i == 0 else f"{mins}分後"
        out.append(f"- {t:%H:%M}（{tag}）: {lv.label if lv else '降水なし'}")
    rain = [(vt, lv) for vt, lv in rows if lv]
    if not rain:
        horizon = int((jst(rows[-1][0]) - base).total_seconds() // 60)
        out.append(f"→ {horizon}分先まで降水なしの見込み")
    else:
        top = max(rain, key=lambda r: r[1].low)
        first = rain[0]
        when = "現在降っています" if first[0] == rows[0][0] else f"{jst(first[0]):%H:%M} ごろから降り出す見込み"
        out.append(f"→ {when}。最大 {top[1].label}（{jst(top[0]):%H:%M}）")
    out.append("※ 1地点（約150m四方）の値。5分ごとの予測です。")
    return "\n".join(out)
