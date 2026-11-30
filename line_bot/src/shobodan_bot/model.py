"""イベントのデータ構造、続報のマージ、カレンダー用タイトル・説明欄の描画(I/Oなし)。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal

Status = Literal["active", "cancelled", "postponed"]


@dataclass
class Rsvp:
    required: bool
    deadline: date | None


@dataclass
class ExtractedEvent:
    """Claudeが1通の連絡から読み取った1イベント分。None は「この連絡には書かれていない」。"""
    event_key: str | None
    status: Status | None  # None は「状態の変化が書かれていない」
    postponed_to: date | None
    series: str | None
    title: str | None
    date: date | None
    meeting_time: time | None
    end: time | None
    meeting_place: str | None
    timeline: list[tuple[str, str]]
    belongings: list[str]
    notes: list[str]
    rsvp: Rsvp | None
    unknown_fields: list[str]


@dataclass
class EventRecord:
    id: str
    status: Status
    postponed_to: date | None
    series: str | None
    title: str
    date: date | None
    meeting_time: time | None
    end: time | None
    meeting_place: str | None
    timeline: list[tuple[str, str]]
    belongings: list[str]
    notes: list[str]
    rsvp: Rsvp | None
    unknown_fields: list[str]
    sources: list[tuple[datetime, str]] = field(default_factory=list)
    gcal_event_id: str | None = None
    gcal_rsvp_event_id: str | None = None
    moved_from: date | None = None
    deleted_in_calendar: bool = False


def md(d: date) -> str:
    return f"{d.month}/{d.day}"


def hm(t: time) -> str:
    return f"{t.hour}:{t.minute:02d}"


def normalize_year(d: date, today: date) -> date:
    """年の省略で過去になってしまった日付(12月に届いた「1/5」など)を翌年にする。"""
    if d <= today - timedelta(days=60):
        try:
            return d.replace(year=d.year + 1)
        except ValueError:  # 2/29
            return d.replace(year=d.year + 1, day=28)
    return d


def _union(old: list[str], new: list[str]) -> tuple[list[str], list[str]]:
    merged, added = list(old), []
    for x in new:
        if x not in merged:
            merged.append(x)
            added.append(x)
    return merged, added


def _apply_status(rec: EventRecord, ex: ExtractedEvent, changes: list[str],
                  old_date: date | None = None) -> None:
    if ex.status in (None, "active"):
        # 日程未定の延期に新しい日付が届いたら、延期の印を外して移動元を残す
        if rec.status == "postponed" and ex.date is not None:
            rec.status = "active"
            if old_date is not None and old_date != rec.date:
                rec.moved_from = old_date
        elif ex.status == "active":
            rec.status = "active"
        return
    if ex.status == "postponed":
        if ex.postponed_to is not None:
            if rec.date is not None and rec.date != ex.postponed_to:
                rec.moved_from = rec.date
            rec.date = ex.postponed_to
            rec.status = "active"
            changes.append(f"{md(ex.postponed_to)}に延期")
        elif rec.status != "postponed":
            rec.status = "postponed"
            changes.append("延期(日程未定)")
    elif ex.status == "cancelled":
        if rec.status != "cancelled":
            changes.append("中止")
        rec.status = "cancelled"
        rec.rsvp = None


def new_record(ex: ExtractedEvent, source: tuple[datetime, str]) -> EventRecord:
    rec = EventRecord(
        id=uuid.uuid4().hex, status="active", postponed_to=None, series=ex.series,
        title=ex.title or "(無題)", date=ex.date, meeting_time=ex.meeting_time, end=ex.end,
        meeting_place=ex.meeting_place, timeline=list(ex.timeline),
        belongings=_union([], ex.belongings)[0], notes=_union([], ex.notes)[0],
        rsvp=ex.rsvp, unknown_fields=list(ex.unknown_fields), sources=[source])
    _apply_status(rec, ex, [])
    return rec


def merge_event(rec: EventRecord, ex: ExtractedEvent,
                source: tuple[datetime, str]) -> tuple[EventRecord, list[str]]:
    """続報を既存イベントに反映する。書かれていない項目(None/空)は前の値を残す。"""
    changes: list[str] = []
    old_date = rec.date

    def put(attr: str, value, label) -> None:
        if value is not None and value != getattr(rec, attr):
            setattr(rec, attr, value)
            changes.append(label(value))

    put("title", ex.title, lambda v: f"タイトルを「{v}」に変更")
    if ex.status != "postponed":
        put("date", ex.date, lambda v: f"日付を{md(v)}に変更")
    put("meeting_time", ex.meeting_time, lambda v: f"集合時刻を{hm(v)}に変更")
    put("end", ex.end, lambda v: f"終了時刻を{hm(v)}に変更")
    put("meeting_place", ex.meeting_place, lambda v: f"集合場所を「{v}」に変更")
    if ex.series:
        rec.series = ex.series
    if ex.timeline and ex.timeline != rec.timeline:
        rec.timeline = list(ex.timeline)
        changes.append("スケジュールを更新")
    rec.belongings, added = _union(rec.belongings, ex.belongings)
    if added:
        changes.append("持ち物に" + "".join(f"「{x}」" for x in added) + "を追加")
    rec.notes, added = _union(rec.notes, ex.notes)
    if added:
        changes.append("注意事項を追加")
    if ex.rsvp is not None and ex.rsvp != rec.rsvp:
        rec.rsvp = ex.rsvp
        if ex.rsvp.required and ex.rsvp.deadline:
            changes.append(f"参加可否の締切を{md(ex.rsvp.deadline)}に設定")
    # 今回の連絡で分かった項目は「不明」から外し、新たに不明と言われた項目は前の値が無いときだけ残す
    known = {k for k in ("date", "meeting_time", "end", "meeting_place") if getattr(rec, k) is not None}
    rec.unknown_fields = sorted((set(rec.unknown_fields) | set(ex.unknown_fields)) - known)
    _apply_status(rec, ex, changes, old_date)
    if all(text != source[1] for _, text in rec.sources):
        rec.sources.append(source)
    return rec, changes


def render_title(rec: EventRecord) -> str:
    if rec.status == "cancelled":
        return "【中止】" + rec.title
    if rec.status == "postponed":
        return "【延期・日程未定】" + rec.title
    return rec.title


def _rsvp_line(rec: EventRecord, group_name: str) -> str | None:
    if rec.rsvp is None or not rec.rsvp.required:
        return None
    if rec.rsvp.deadline is None:
        return f"LINEグループ「{group_name}」の投票で回答(締切不明・要確認)"
    return f"LINEグループ「{group_name}」の投票で回答({md(rec.rsvp.deadline)}締切)"


def render_description(rec: EventRecord, group_name: str) -> str:
    lines: list[str] = []
    if rec.status == "cancelled":
        lines.append("⚠️ 中止になりました")
    elif rec.status == "postponed":
        lines.append("⚠️ 延期になりました(新しい日程は未定)")
    lines.append(f"🚒 {rec.title}")
    meet = " ".join(x for x in (hm(rec.meeting_time) if rec.meeting_time else None,
                                rec.meeting_place) if x)
    if meet:
        lines.append(f"集合: {meet}")
    if rec.moved_from:
        lines.append(f"{md(rec.moved_from)}から延期")
    if rec.timeline:
        lines.append("■ スケジュール")
        lines += [f"{t} {what}".strip() for t, what in rec.timeline]
    if rec.belongings:
        lines += ["■ 持ち物", "、".join(rec.belongings)]
    if rec.notes:
        lines += ["■ その他", *rec.notes]
    rsvp = _rsvp_line(rec, group_name)
    if rsvp:
        lines += ["■ 参加可否", rsvp]
    lines.append("—— 元の連絡 ——")
    lines += [f"[{md(when)} 受信] {text}" for when, text in rec.sources]
    return "\n".join(lines)


def render_rsvp_title(recs: list[EventRecord], deadline: date) -> str:
    name = recs[0].title if len(recs) == 1 else f"{recs[0].title}ほか{len(recs) - 1}件"
    return f"【要返信】{name}の参加可否({md(deadline)}締切)"


def render_rsvp_description(recs: list[EventRecord], group_name: str) -> str:
    lines = [f"回答方法: LINEグループ「{group_name}」の投票で回答", "対象イベント:"]
    for r in recs:
        when = md(r.date) if r.date else "日付未定"
        at = f" {hm(r.meeting_time)}" if r.meeting_time else ""
        lines.append(f"・{when}{at} {r.title}")
    return "\n".join(lines)
