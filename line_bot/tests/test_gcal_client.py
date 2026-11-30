from datetime import date, time

import pytest
from conftest import make_record
from shobodan_bot.gcal_client import Calendar, GoogleAuthExpired, build_allday_body, build_event_body


class FakeResp:
    def __init__(self, status):
        self.status, self.reason = status, "x"


def http_error(status):
    from googleapiclient.errors import HttpError
    return HttpError(FakeResp(status), b"{}")


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeEvents:
    def __init__(self):
        self.calls, self.patch_error, self.get_status, self.n = [], None, "confirmed", 0

    def insert(self, calendarId, body):
        self.calls.append(("insert", body))
        self.n += 1
        return _Req(lambda: {"id": f"new{self.n}"})

    def get(self, calendarId, eventId):
        return _Req(lambda: {"id": eventId, "status": self.get_status})

    def patch(self, calendarId, eventId, body):
        self.calls.append(("patch", eventId, body))
        def run():
            if self.patch_error:
                raise self.patch_error
            return {"id": eventId}
        return _Req(run)

    def delete(self, calendarId, eventId):
        self.calls.append(("delete", eventId))
        def run():
            raise http_error(410)
        return _Req(run)


class FakeService:
    def __init__(self):
        self.ev = FakeEvents()

    def events(self):
        return self.ev


def test_body_timed_with_end():
    b = build_event_body(make_record(date=date(2026, 12, 6), meeting_time=time(8, 30), end=time(11, 30)), "○○分団")
    assert b["start"] == {"dateTime": "2026-12-06T08:30:00", "timeZone": "Asia/Tokyo"}
    assert b["end"]["dateTime"] == "2026-12-06T11:30:00"
    assert b["summary"] == "訓練" and b["description"].startswith("🚒 訓練")


def test_body_end_before_start_falls_back_to_one_hour():
    b = build_event_body(make_record(date=date(2026, 12, 6), meeting_time=time(8, 30), end=time(8, 0)), "g")
    assert b["end"]["dateTime"] == "2026-12-06T09:30:00"


def test_body_allday_when_no_time():
    b = build_event_body(make_record(date=date(2026, 12, 6)), "g")
    assert b["start"] == {"date": "2026-12-06"} and b["end"] == {"date": "2026-12-07"}


def test_allday_body():
    b = build_allday_body("【要返信】x", "desc", date(2026, 11, 25))
    assert b == {"summary": "【要返信】x", "description": "desc",
                 "start": {"date": "2026-11-25"}, "end": {"date": "2026-11-26"}}


def test_upsert_insert_then_patch_and_deleted_returns_none():
    svc = FakeService()
    cal = Calendar(svc, "primary")
    assert cal.upsert(None, {"summary": "a"}) == "new1"
    assert cal.upsert("new1", {"summary": "b"}) == "new1"
    svc.ev.patch_error = http_error(410)
    assert cal.upsert("new1", {"summary": "c"}) is None


def test_upsert_on_cancelled_event_returns_none_without_patch():
    svc = FakeService()
    svc.ev.get_status = "cancelled"
    assert Calendar(svc, "primary").upsert("e1", {"summary": "x"}) is None
    assert not [c for c in svc.ev.calls if c[0] == "patch"]


def test_delete_ignores_gone():
    Calendar(FakeService(), "primary").delete("e1")


def test_refresh_error_becomes_auth_expired():
    from google.auth.exceptions import RefreshError

    class Boom(FakeService):
        def events(self):
            raise RefreshError("invalid_grant: Token has been expired or revoked.")

    with pytest.raises(GoogleAuthExpired):
        Calendar(Boom(), "primary").upsert(None, {"summary": "x"})


def test_patch_clears_other_time_kind():
    svc = FakeService()
    cal = Calendar(svc, "primary")
    cal.upsert("e1", {"start": {"date": "2026-12-06"}, "end": {"date": "2026-12-07"}})
    body = [c for c in svc.ev.calls if c[0] == "patch"][-1][2]
    assert body["start"] == {"date": "2026-12-06", "dateTime": None, "timeZone": None}
    cal.upsert("e1", {"start": {"dateTime": "2026-12-06T08:30:00", "timeZone": "Asia/Tokyo"}})
    body = [c for c in svc.ev.calls if c[0] == "patch"][-1][2]
    assert body["start"] == {"dateTime": "2026-12-06T08:30:00", "timeZone": "Asia/Tokyo", "date": None}


def test_from_service_account_uses_calendar_scope(monkeypatch):
    import google.oauth2.service_account as sa
    import googleapiclient.discovery as disc
    seen = {}

    def fake_info(info, scopes):
        seen["info"], seen["scopes"] = info, scopes
        return "creds"

    monkeypatch.setattr(sa.Credentials, "from_service_account_info", staticmethod(fake_info))
    monkeypatch.setattr(disc, "build", lambda *a, **kw: ("svc", kw["credentials"]))
    cal = Calendar.from_service_account('{"client_email": "bot@x.iam.gserviceaccount.com"}', "me@gmail.com")
    assert seen["info"] == {"client_email": "bot@x.iam.gserviceaccount.com"}
    assert seen["scopes"] == ["https://www.googleapis.com/auth/calendar.events"]
    assert cal.service == ("svc", "creds") and cal.calendar_id == "me@gmail.com"


def test_insert_without_calendar_access_raises_access_error():
    from shobodan_bot.gcal_client import CalendarAccessDenied

    class NoAccess(FakeEvents):
        def insert(self, calendarId, body):
            def run():
                raise http_error(404)
            return _Req(run)

    svc = FakeService()
    svc.ev = NoAccess()
    with pytest.raises(CalendarAccessDenied):
        Calendar(svc, "me@gmail.com").upsert(None, {"summary": "x"})
