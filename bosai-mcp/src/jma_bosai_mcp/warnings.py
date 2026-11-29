"""警報・注意報（2026年の新体系、bosai/warning/data/r8/{office}.json）。

コード表は気象庁の警報ページ（bosai/warning/）の JS から抽出したもの。docs/endpoints.md 参照。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

URL = "https://www.jma.go.jp/bosai/warning/data/r8/{office}.json"
AREA_URL = "https://www.jma.go.jp/bosai/common/const/area.json"

# レベル: 20=注意報 30=警報 40=危険警報 50=特別警報
_SUFFIX = {20: "注意報", 30: "警報", 40: "危険警報", 50: "特別警報"}
# (現象名, レベル)。風・風雪・雪は段階で名前が変わる（強風→暴風 など）
CODES: dict[str, tuple[str, int]] = {
    "10": ("大雨", 20), "03": ("大雨", 30), "43": ("大雨", 40), "33": ("大雨", 50),
    "29": ("土砂災害", 20), "09": ("土砂災害", 30), "49": ("土砂災害", 40), "39": ("土砂災害", 50),
    "19": ("高潮", 20), "08": ("高潮", 30), "48": ("高潮", 40), "38": ("高潮", 50),
    "15": ("強風", 20), "05": ("暴風", 30), "35": ("暴風", 50),
    "13": ("風雪", 20), "02": ("暴風雪", 30), "32": ("暴風雪", 50),
    "12": ("大雪", 20), "06": ("大雪", 30), "36": ("大雪", 50),
    "16": ("波浪", 20), "07": ("波浪", 30), "37": ("波浪", 50),
    "14": ("雷", 20), "17": ("融雪", 20), "20": ("濃霧", 20), "21": ("乾燥", 20),
    "22": ("なだれ", 20), "23": ("低温", 20), "24": ("霜", 20), "25": ("着氷", 20),
    "26": ("着雪", 20),
}
# 警戒レベルと連動する現象
_ALERT_LEVEL_LINKED = {"大雨", "土砂災害", "高潮"}
ACTIVE = {"発表", "継続"}


@dataclass(frozen=True)
class Warning:
    code: str
    name: str
    level: int | None  # 20/30/40/50。不明コードは None
    status: str

    @property
    def label(self) -> str:
        if self.level is None:
            return f"不明な種別（code={self.code}）"
        phen = self.name
        s = f"{phen}{_SUFFIX[self.level]}"
        if phen in _ALERT_LEVEL_LINKED:
            s += f"（警戒レベル{self.level // 10}相当）"
        return s


def office_of(city: str, area: dict[str, Any]) -> tuple[str, str]:
    """市町村コード → (府県予報区コード, 市町村名)。area.json から親をたどる。"""
    c20 = area["class20s"].get(city)
    if c20 is None:
        raise KeyError(f"市町村コード {city} が area.json にありません")
    c15 = area["class15s"][c20["parent"]]
    c10 = area["class10s"][c15["parent"]]
    return c10["parent"], c20["name"]


def active_for(reports: list[dict[str, Any]], area_code: str) -> tuple[list[Warning], str | None]:
    """全報（電文種別ごと）を合わせて、その地域で発表・継続中のものを返す。最新の発表時刻も返す。"""
    found: dict[str, Warning] = {}
    latest: str | None = None
    for r in reports:
        items = [it for key in ("class20Items", "class10Items")
                 for it in r["warning"].get(key, []) if it["areaCode"] == area_code]
        if not items:
            continue
        rd = r["reportDatetime"]
        latest = rd if latest is None or rd > latest else latest
        for it in items:
            for k in it["kinds"]:
                code, status = k.get("code"), k["status"]
                if code is None or status not in ACTIVE:
                    continue
                name, level = CODES.get(code, ("", None))
                found[code] = Warning(code, name, level, status)
    ws = sorted(found.values(), key=lambda w: (-(w.level or 0), w.code))
    return ws, latest


def format_warnings(city_name: str, ws: list[Warning], latest: str | None) -> str:
    head = f"{city_name}の警報・注意報"
    if latest:
        head += f"（{latest} 時点の発表）"
    if not ws:
        return f"{head}\n発表中の警報・注意報はありません。"
    lines = [head] + [f"- {w.label} [{w.status}]" for w in ws]
    return "\n".join(lines)
