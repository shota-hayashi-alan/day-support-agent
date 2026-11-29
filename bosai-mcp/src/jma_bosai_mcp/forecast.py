"""天気予報（bosai/forecast/data/forecast/{office}.json）。[0]=3日予報、[1]=週間予報。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .telops import TELOPS

URL = "https://www.jma.go.jp/bosai/forecast/data/forecast/{office}.json"
_WD = "月火水木金土日"


def _d(s: str) -> date:
    return datetime.fromisoformat(s).date()


def _fmt_date(d: date) -> str:
    return f"{d.month}/{d.day}({_WD[d.weekday()]})"


def _clean(s: str) -> str:
    return " ".join(s.replace("　", " ").split())


def _area_index(ts: dict[str, Any], area: str | None) -> int:
    if area is None:
        return 0
    for i, a in enumerate(ts["areas"]):
        if a["area"]["code"] == area:
            return i
    codes = ", ".join(f'{a["area"]["code"]}={a["area"]["name"]}' for a in ts["areas"])
    raise KeyError(f"地域コード {area} がありません（{codes}）")


def format_forecast(data: list[dict[str, Any]], area: str | None = None) -> str:
    """area は一次細分区域コード（例 美濃地方=210010）。気温地点は同じ並び順の地点（美濃→岐阜）。"""
    short, week = data[0], data[1]
    ts_w, ts_p, ts_t = short["timeSeries"][:3]
    i = _area_index(ts_w, area)
    a_w, a_p, a_t = ts_w["areas"][i], ts_p["areas"][i], ts_t["areas"][i]
    today = _d(short["reportDatetime"])

    out = [f'{short["publishingOffice"]} {short["reportDatetime"]} 発表',
           f'■ {a_w["area"]["name"]}（気温は{a_t["area"]["name"]}）']

    # 気温: 00:00 の値はその日の最低、09:00 の値はその日の最高。今日の最低は発表時点で過去なので出さない
    tmin: dict[date, str] = {}
    tmax: dict[date, str] = {}
    for t, v in zip(ts_t["timeDefines"], a_t["temps"]):
        dt = datetime.fromisoformat(t)
        if dt.hour == 9:
            tmax[dt.date()] = v
        elif dt.hour == 0 and dt.date() != today:
            tmin[dt.date()] = v

    pops: dict[date, list[str]] = {}
    for t, v in zip(ts_p["timeDefines"], a_p["pops"]):
        dt = datetime.fromisoformat(t)
        pops.setdefault(dt.date(), []).append(f"{dt.hour:02d}-{(dt.hour + 6) % 24:02d}時 {v}%")

    for t, w, wind in zip(ts_w["timeDefines"], a_w["weathers"], a_w["winds"]):
        d = _d(t)
        line = f"{_fmt_date(d)} {_clean(w)}"
        temp = []
        if d in tmin:
            temp.append(f"最低{tmin[d]}℃")
        if d in tmax:
            temp.append(f"最高{tmax[d]}℃")
        if temp:
            line += " / " + " ".join(temp)
        out.append(line)
        if d in pops:
            out.append("  降水確率: " + ", ".join(pops[d]))
        out.append(f"  風: {_clean(wind)}")

    # 週間予報（明後日以降。3日予報と重なる日は省く）
    wts_w, wts_t = week["timeSeries"][:2]
    j = _area_index(wts_w, area)
    ww, wt = wts_w["areas"][j], wts_t["areas"][j]
    shown = {_d(t) for t in ts_w["timeDefines"]}
    rows = []
    for k, t in enumerate(wts_w["timeDefines"]):
        d = _d(t)
        if d in shown:
            continue
        pop = ww["pops"][k] or "-"
        rel = ww.get("reliabilities", [""] * 99)[k]
        lo, hi = wt["tempsMin"][k] or "-", wt["tempsMax"][k] or "-"
        row = f"{_fmt_date(d)} {TELOPS.get(ww['weatherCodes'][k], '天気コード' + ww['weatherCodes'][k])}"
        row += f" 降水{pop}% {lo}/{hi}℃"
        if rel:
            row += f" 信頼度{rel}"
        rows.append(row)
    if rows:
        out.append(f'■ 週間予報（{week["reportDatetime"]} 発表、気温は{wt["area"]["name"]}）')
        out.extend(rows)
    return "\n".join(out)

