"""Claudeで消防団の連絡を構造化する。出力はJSONスキーマ(structured outputs)で固定する。"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, time

from .model import EventRecord, ExtractedEvent, Rsvp

log = logging.getLogger(__name__)
WEEKDAYS = "月火水木金土日"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = ("claude-opus-", "claude-sonnet-", "claude-fable-")


def _nullable(t: str, desc: str) -> dict:
    return {"type": [t, "null"], "description": desc}


_EVENT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["event_key", "status", "postponed_to", "series", "title", "date", "meeting_time",
                 "end", "meeting_place", "timeline", "belongings", "notes", "rsvp", "unknown_fields"],
    "properties": {
        "event_key": _nullable("string", "続報なら既存イベントのid。新しいイベントならnull"),
        "status": {"anyOf": [{"type": "string", "enum": ["active", "cancelled", "postponed"]}, {"type": "null"}],
                   "description": "中止・延期・再開がこの連絡に書かれていればその状態。書かれていなければnull"},
        "postponed_to": _nullable("string", "延期後の日付 YYYY-MM-DD。未定ならnull"),
        "series": _nullable("string", "数日続く活動の共通名(例: 年末夜警)"),
        "title": _nullable("string", "イベント名。続報で書かれていなければnull"),
        "date": _nullable("string", "YYYY-MM-DD"),
        "meeting_time": _nullable("string", "集合時刻 HH:MM"),
        "end": _nullable("string", "終了・解散時刻 HH:MM"),
        "meeting_place": _nullable("string", "集合場所"),
        "timeline": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["time", "what"],
            "properties": {"time": {"type": "string"}, "what": {"type": "string"}}}},
        "belongings": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}, "description": "服装・雨天時など、その他の注意"},
        "rsvp": {"anyOf": [{"type": "null"}, {
            "type": "object", "additionalProperties": False, "required": ["required", "deadline"],
            "properties": {"required": {"type": "boolean"},
                           "deadline": _nullable("string", "回答締切 YYYY-MM-DD")}}]},
        "unknown_fields": {"type": "array", "items": {"type": "string"},
                           "description": "原文から読み取れなかった項目名(date, meeting_time, end, meeting_place)"},
    },
}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["is_shobodan_notice", "events"],
    "properties": {
        "is_shobodan_notice": {"type": "boolean"},
        "events": {"type": "array", "items": _EVENT},
    },
}

INSTRUCTIONS = """あなたは地元の消防団の連絡(LINEで転送されたもの)を読み取り、カレンダー登録用に整理する係です。
規則:
- 原文に書かれていない値は推測せず null にし、読み取れなかった項目名を unknown_fields に入れてください。
- 1通に複数のイベントが含まれる場合は、events にすべて入れてください。
- 数日続く活動(例: 年末夜警)は日ごとに別のイベントに分け、series に共通名、title に「名前(n/N日目)」を入れてください。
- 既存イベントの続報(持ち物追加・時間変更・中止・延期など)なら、その id を event_key に入れ、この連絡に書かれている項目だけを埋めてください(書かれていない項目は null か空配列)。
- 「中止」なら status=cancelled、「延期」なら status=postponed とし、新しい日付が書かれていれば postponed_to に入れてください。
- 新しいイベントは status=active にしてください。続報で中止・延期・再開が書かれていなければ status は null にしてください。
- 年が省略された日付は、今日を基準に最も自然な年(通常は今日以降)で解釈してください。
- 参加可否の回答(投票など)を求めていれば rsvp.required=true とし、締切を deadline に入れてください。
- 消防団の連絡でなければ is_shobodan_notice=false、events は空にしてください。"""


@dataclass
class Extraction:
    is_notice: bool
    events: list[ExtractedEvent]


def build_prompt(texts: list[tuple[datetime, str]], today: date, existing: list[EventRecord]) -> str:
    lines = [INSTRUCTIONS, "", f"今日: {today.isoformat()}({WEEKDAYS[today.weekday()]})", "", "既存イベント:"]
    if existing:
        for r in existing:
            d = r.date.isoformat() if r.date else "日付未定"
            lines.append(f"- id={r.id} / {d} / {r.title} / {r.status}")
    else:
        lines.append("(なし)")
    lines += ["", "受信した連絡:"]
    for when, text in texts:
        lines += [f"[{when.month}/{when.day} {when.hour}:{when.minute:02d} 受信]", text]
    return "\n".join(lines)


def _date(v, name: str, unknown: list[str]) -> date | None:
    if v is None:
        return None
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        unknown.append(name)
        return None


def _time(v, name: str, unknown: list[str]) -> time | None:
    if v is None:
        return None
    try:
        return time.fromisoformat(v)
    except (TypeError, ValueError):
        unknown.append(name)
        return None


def _event(e: dict) -> ExtractedEvent:
    unknown = [str(x) for x in e.get("unknown_fields") or []]
    rsvp = None
    if isinstance(e.get("rsvp"), dict):
        rsvp = Rsvp(bool(e["rsvp"].get("required")), _date(e["rsvp"].get("deadline"), "rsvp", unknown))
    raw_status = e.get("status")
    status = raw_status if raw_status in ("active", "cancelled", "postponed", None) else None
    timeline = [(str(t.get("time", "")), str(t.get("what", ""))) for t in e.get("timeline") or []
                if isinstance(t, dict)]
    return ExtractedEvent(
        event_key=e.get("event_key") or None, status=status,
        postponed_to=_date(e.get("postponed_to"), "postponed_to", unknown),
        series=e.get("series") or None, title=e.get("title") or None,
        date=_date(e.get("date"), "date", unknown),
        meeting_time=_time(e.get("meeting_time"), "meeting_time", unknown),
        end=_time(e.get("end"), "end", unknown),
        meeting_place=e.get("meeting_place") or None, timeline=timeline,
        belongings=[str(x) for x in e.get("belongings") or []],
        notes=[str(x) for x in e.get("notes") or []],
        rsvp=rsvp, unknown_fields=sorted(set(unknown)))


def parse_output(data: dict) -> Extraction:
    events = [_event(e) for e in data.get("events") or [] if isinstance(e, dict)]
    return Extraction(bool(data.get("is_shobodan_notice")) and bool(events), events)


def build_client(api_key: str):
    """Lambdaのタイムアウト内に収まるよう、待ち時間と再試行を抑えたクライアント。"""
    import anthropic
    return anthropic.Anthropic(api_key=api_key, timeout=90, max_retries=1)


def extract(client, model: str, texts: list[tuple[datetime, str]], today: date,
            existing: list[EventRecord]) -> Extraction:
    kwargs = dict(
        model=model,
        max_tokens=16000,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": build_prompt(texts, today, existing)}],
    )
    if model.startswith(FALLBACK_MODELS):  # Haikuにはサーバー側の再試行(fallbacks)がない
        kwargs.update(betas=[FALLBACK_BETA], fallbacks="default")
    resp = client.beta.messages.create(**kwargs)
    if resp.stop_reason == "refusal":
        log.warning("Claude declined the request")
        return Extraction(False, [])
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        return Extraction(False, [])
    return parse_output(json.loads(text))
