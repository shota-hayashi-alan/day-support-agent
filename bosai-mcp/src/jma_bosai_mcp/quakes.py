"""地震情報。主: P2P地震情報 API（code=551）、予備: 気象庁 bosai/quake/data/list.json。"""
from __future__ import annotations

from typing import Any

P2P_URL = "https://api.p2pquake.net/v2/history?codes=551&limit={limit}"
JMA_URL = "https://www.jma.go.jp/bosai/quake/data/list.json"

# P2P の maxScale / scale
SCALE = {10: "1", 20: "2", 30: "3", 40: "4", 45: "5弱", 46: "5弱以上（推定）", 50: "5強",
         55: "6弱", 60: "6強", 70: "7"}
TSUNAMI = {"None": "なし", "Unknown": "不明", "Checking": "調査中",
           "NonEffective": "若干の海面変動（被害の心配なし）", "Watch": "津波注意報", "Warning": "津波警報"}
ISSUE = {"ScalePrompt": "震度速報", "Destination": "震源情報", "ScaleAndDestination": "震源・震度情報",
         "DetailScale": "各地の震度情報", "Foreign": "遠地地震", "Other": "その他"}
JMA_MAXI = {"5-": "5弱", "5+": "5強", "6-": "6弱", "6+": "6強"}


def _p2p_line(q: dict[str, Any]) -> str:
    e = q["earthquake"]
    h = e.get("hypocenter") or {}
    name = h.get("name") or "震源未確定"
    mag = h.get("magnitude", -1)
    depth = h.get("depth", -1)
    parts = [e["time"], name]
    parts.append(f"M{mag}" if mag is not None and mag >= 0 else "M不明")
    if depth == 0:
        parts.append("深さごく浅い")
    elif depth is not None and depth > 0:
        parts.append(f"深さ{depth}km")
    parts.append(f'最大震度{SCALE.get(e.get("maxScale"), "不明")}')
    parts.append(f'津波: {TSUNAMI.get(e.get("domesticTsunami"), e.get("domesticTsunami") or "不明")}')
    kind = ISSUE.get(q.get("issue", {}).get("type"), "")
    return " / ".join(parts) + (f"（{kind}）" if kind else "")


def format_p2p(items: list[dict[str, Any]], limit: int) -> str:
    """同じ地震の続報（震度速報→震源・震度）はまとめ、最新の報だけ出す。API は新しい順。"""
    seen: set[tuple[str, str]] = set()
    lines = []
    for q in items:
        e = q.get("earthquake") or {}
        key = (e.get("time", ""), (e.get("hypocenter") or {}).get("name", ""))
        # 震度速報は震源名が空なので、同時刻の後続報と同一視する
        tkey = (e.get("time", ""), "")
        if key in seen or tkey in seen:
            continue
        seen.add(key)
        seen.add(tkey)
        lines.append("- " + _p2p_line(q))
        if len(lines) >= limit:
            break
    if not lines:
        return "最近の地震情報はありません。"
    return "最近の地震（新しい順）\n" + "\n".join(lines)


def format_jma_list(items: list[dict[str, Any]], limit: int) -> str:
    seen: set[str] = set()
    lines = []
    for q in items:
        eid = q.get("eid")
        if eid in seen:
            continue
        seen.add(eid)
        maxi = q.get("maxi") or ""
        mag = q.get("mag") or ""
        lines.append(
            f'- {q.get("at", "")} / {q.get("anm") or "震源未確定"} / '
            f'{"M" + mag if mag else "M不明"} / 最大震度{JMA_MAXI.get(maxi, maxi) or "不明"}（{q.get("ttl", "")}）'
        )
        if len(lines) >= limit:
            break
    if not lines:
        return "最近の地震情報はありません。"
    return "最近の地震（新しい順、気象庁の地震一覧より。津波の有無はこの一覧からは取れません）\n" + "\n".join(lines)
