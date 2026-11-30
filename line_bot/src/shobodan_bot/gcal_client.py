"""Googleカレンダー操作。サービスアカウントで認証し、本人が共有したカレンダーに書き込む。"""
from __future__ import annotations

import functools
from datetime import date, datetime, timedelta

from .model import EventRecord, render_description, render_title

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
TZ = "Asia/Tokyo"


class GoogleAuthExpired(Exception):
    """サービスアカウントの鍵が無効(削除・取り消し)になった。鍵の再登録が必要。"""


class CalendarAccessDenied(Exception):
    """カレンダーが見つからない・書き込めない(サービスアカウントに共有されていない、IDの誤りなど)。"""


def build_event_body(rec: EventRecord, group_name: str) -> dict:
    body = {"summary": render_title(rec), "description": render_description(rec, group_name)}
    if rec.meeting_time is None:
        body["start"] = {"date": rec.date.isoformat()}
        body["end"] = {"date": (rec.date + timedelta(days=1)).isoformat()}
        return body
    start = datetime.combine(rec.date, rec.meeting_time)
    end = datetime.combine(rec.date, rec.end) if rec.end else None
    if end is None or end <= start:
        end = start + timedelta(hours=1)
    body["start"] = {"dateTime": start.isoformat(), "timeZone": TZ}
    body["end"] = {"dateTime": end.isoformat(), "timeZone": TZ}
    return body


def build_allday_body(title: str, description: str, day: date) -> dict:
    return {"summary": title, "description": description,
            "start": {"date": day.isoformat()},
            "end": {"date": (day + timedelta(days=1)).isoformat()}}


def _auth_guard(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        from google.auth.exceptions import RefreshError
        try:
            return fn(*args, **kwargs)
        except RefreshError as e:
            raise GoogleAuthExpired(str(e)) from e
    return wrapper


def _for_patch(body: dict) -> dict:
    """patchは差分マージなので、終日⇔時刻ありを切り替えるときは反対側の項目をnullで消す。"""
    out = dict(body)
    for key in ("start", "end"):
        if key in out:
            v = dict(out[key])
            if "date" in v:
                v.setdefault("dateTime", None)
                v.setdefault("timeZone", None)
            else:
                v.setdefault("date", None)
            out[key] = v
    return out


def _gone(e) -> bool:
    return getattr(getattr(e, "resp", None), "status", None) in (404, 410)


class Calendar:
    def __init__(self, service, calendar_id: str):
        self.service = service
        self.calendar_id = calendar_id

    @classmethod
    def from_service_account(cls, key_json: str, calendar_id: str) -> "Calendar":
        import json

        from google.oauth2 import service_account
        from googleapiclient.discovery import build
        creds = service_account.Credentials.from_service_account_info(json.loads(key_json), scopes=SCOPES)
        return cls(build("calendar", "v3", credentials=creds, cache_discovery=False), calendar_id)

    @_auth_guard
    def upsert(self, event_id: str | None, body: dict) -> str | None:
        """新規作成または更新してイベントIDを返す。本人がカレンダーで削除済みなら None。"""
        from googleapiclient.errors import HttpError
        events = self.service.events()
        if event_id is None:
            try:
                return events.insert(calendarId=self.calendar_id, body=body).execute()["id"]
            except HttpError as e:
                if getattr(e.resp, "status", None) in (403, 404):
                    raise CalendarAccessDenied(str(e)) from e
                raise
        try:
            current = events.get(calendarId=self.calendar_id, eventId=event_id).execute()
            if current.get("status") == "cancelled":
                return None
            events.patch(calendarId=self.calendar_id, eventId=event_id, body=_for_patch(body)).execute()
            return event_id
        except HttpError as e:
            if _gone(e):
                return None
            raise

    @_auth_guard
    def delete(self, event_id: str) -> None:
        from googleapiclient.errors import HttpError
        try:
            self.service.events().delete(calendarId=self.calendar_id, eventId=event_id).execute()
        except HttpError as e:
            if not _gone(e):
                raise
