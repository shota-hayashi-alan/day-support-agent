"""1回分の受信バッチを処理する: 抽出 → 既存イベントとのマージ → カレンダー反映 → 返信文。"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Callable

from .extract import Extraction
from .gcal_client import Calendar, CalendarAccessDenied, GoogleAuthExpired, build_allday_body, build_event_body
from .model import (EventRecord, ExtractedEvent, hm, md, merge_event, new_record, normalize_year,
                    render_rsvp_description, render_rsvp_title, render_title)
from .repo import Repo

log = logging.getLogger(__name__)
WEEKDAYS = "月火水木金土日"
UNKNOWN_LABELS = {"meeting_time": "集合時刻", "end": "終了時刻", "meeting_place": "集合場所"}
NOT_NOTICE = "消防団の連絡として読み取れませんでした"


@dataclass
class Deps:
    repo: Repo
    calendar: Calendar
    extract: Callable[[list[tuple[datetime, str]], date, list[EventRecord]], Extraction]
    group_name: str


@dataclass
class _Touched:
    rec: EventRecord
    is_new: bool
    changes: list[str]
    unknown: list[str]
    line: str | None = None  # エラー等で決まった行(Noneなら通常の行を作る)


def _normalize(ex: ExtractedEvent, today: date) -> ExtractedEvent:
    def n(d):
        return normalize_year(d, today) if d else d
    rsvp = replace(ex.rsvp, deadline=n(ex.rsvp.deadline)) if ex.rsvp else None
    return replace(ex, date=n(ex.date), postponed_to=n(ex.postponed_to), rsvp=rsvp)


def _unknown_suffix(t: _Touched) -> str:
    labels = [UNKNOWN_LABELS[k] for k in UNKNOWN_LABELS
              if k in t.unknown and getattr(t.rec, k) is None]
    return f" ⚠️ {'・'.join(labels)}は不明" if labels else ""


def _new_line(t: _Touched) -> str:
    r = t.rec
    s = f"📅 登録しました: {md(r.date)}({WEEKDAYS[r.date.weekday()]})"
    if r.meeting_time:
        s += f" {hm(r.meeting_time)}"
    s += f" {render_title(r)}"
    if r.meeting_place:
        s += f" @{r.meeting_place}"
    if r.belongings:
        s += f" / 持ち物{len(r.belongings)}点"
    if r.rsvp and r.rsvp.required:
        s += f" / 【要返信】{md(r.rsvp.deadline)}締切" if r.rsvp.deadline else " / 【要返信】締切不明"
    return s + _unknown_suffix(t)


def _update_line(t: _Touched) -> str:
    r = t.rec
    when = md(r.date) if r.date else "日付未定"
    return f"🔁 更新: 『{r.title}({when})』 {'、'.join(t.changes) or '変更なし'}" + _unknown_suffix(t)


def process_batch(deps: Deps, texts: list[tuple[datetime, str]], today: date) -> str:
    existing = deps.repo.list_relevant_events(today)
    result = deps.extract(texts, today, existing)
    if not result.is_notice:
        return NOT_NOTICE
    source = (texts[-1][0], "\n".join(t for _, t in texts))
    by_id = {r.id: r for r in existing}

    touched: list[_Touched] = []
    for ex in result.events:
        ex = _normalize(ex, today)
        base = by_id.get(ex.event_key) if ex.event_key else None
        if base is None and ex.event_key:
            base = deps.repo.get_event(ex.event_key)
        if base is None:
            rec = new_record(ex, source)
            t = _Touched(rec, True, [], ex.unknown_fields)
        else:
            rec, changes = merge_event(base, ex, source)
            t = _Touched(rec, False, changes, ex.unknown_fields)
        by_id[rec.id] = rec
        touched.append(t)
        try:
            _sync_event(deps, t)
        except (GoogleAuthExpired, CalendarAccessDenied):
            raise
        except Exception:
            log.exception("calendar sync failed: %s", rec.title)
            t.line = f"⚠️ 『{rec.title}』の登録に失敗しました"

    ok = [t for t in touched if t.line is None]
    dirty: set[str] = set()
    try:
        dirty = _sync_rsvp(deps, [t.rec for t in ok], by_id)
    except (GoogleAuthExpired, CalendarAccessDenied):
        raise
    except Exception:
        log.exception("rsvp sync failed")
        for t in ok:
            if t.rec.rsvp and t.rec.rsvp.required:
                t.line = f"⚠️ 『{t.rec.title}』の【要返信】予定の登録に失敗しました"

    # 今回触れたイベントと、【要返信】の付け替えで変わった他のイベントを保存する
    for rid in {t.rec.id for t in touched} | dirty:
        deps.repo.save_event(by_id[rid])

    return "\n".join(t.line or (_new_line(t) if t.is_new else _update_line(t)) for t in touched)


def _sync_event(deps: Deps, t: _Touched) -> None:
    rec = t.rec
    if rec.date is None:
        t.line = f"⚠️ 日時が読み取れませんでした: {rec.title}"
        return
    if rec.deleted_in_calendar:
        t.line = f"⚠️ 『{rec.title}』はカレンダーで削除されているため更新しませんでした"
        return
    eid = deps.calendar.upsert(rec.gcal_event_id, build_event_body(rec, deps.group_name))
    if eid is None:
        rec.deleted_in_calendar = True
        t.line = f"⚠️ 『{rec.title}』はカレンダーで削除されているため更新しませんでした"
    else:
        rec.gcal_event_id = eid


def _needs_rsvp(r: EventRecord) -> bool:
    return (r.status != "cancelled" and not r.deleted_in_calendar and r.rsvp is not None
            and r.rsvp.required and r.rsvp.deadline is not None)


def _sync_rsvp(deps: Deps, recs: list[EventRecord], all_recs: dict[str, EventRecord]) -> set[str]:
    """【要返信】予定を締切日ごとに1つ作る・更新する。不要になったものは消す。変更したイベントのidを返す。"""
    dirty: set[str] = set()
    # 1) 今回のイベントで、要返信でなくなったもの(中止など)や締切が変わったものを、
    #    既存の【要返信】予定から外す。残った他のイベントで予定を作り直す
    for r in recs:
        if not r.gcal_rsvp_event_id:
            continue
        old = r.gcal_rsvp_event_id
        others = [o for o in all_recs.values()
                  if o.gcal_rsvp_event_id == old and o is not r and _needs_rsvp(o)]
        moved = _needs_rsvp(r) and any(o.rsvp.deadline != r.rsvp.deadline for o in others)
        if not _needs_rsvp(r) or moved:
            r.gcal_rsvp_event_id = None
            if others:
                others.sort(key=lambda m: (m.date or date.max, m.title))
                deps.calendar.upsert(old, build_allday_body(
                    render_rsvp_title(others, others[0].rsvp.deadline),
                    render_rsvp_description(others, deps.group_name), others[0].rsvp.deadline))
            else:
                deps.calendar.delete(old)
    # 2) 締切日ごとにまとめて作成・更新
    groups: dict[date, list[EventRecord]] = {}
    for r in recs:
        if _needs_rsvp(r):
            groups.setdefault(r.rsvp.deadline, []).append(r)
    for deadline, members in groups.items():
        eid = next((m.gcal_rsvp_event_id for m in members if m.gcal_rsvp_event_id), None)
        if eid:  # 同じ【要返信】予定に入っている、今回触れていないイベントも説明欄に残す
            for o in all_recs.values():
                if o.gcal_rsvp_event_id == eid and o not in members and _needs_rsvp(o):
                    members.append(o)
        members.sort(key=lambda m: (m.date or date.max, m.title))
        body = build_allday_body(render_rsvp_title(members, deadline),
                                 render_rsvp_description(members, deps.group_name), deadline)
        new_id = deps.calendar.upsert(eid, body)
        for m in members:
            if m.gcal_rsvp_event_id != new_id:
                m.gcal_rsvp_event_id = new_id
                dirty.add(m.id)
    return dirty
