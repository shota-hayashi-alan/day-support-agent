from datetime import date, datetime, time

import boto3
import pytest
from conftest import make_record
from moto import mock_aws
from shobodan_bot.extract import Extraction
from shobodan_bot.gcal_client import GoogleAuthExpired
from shobodan_bot.line_api import JST
from shobodan_bot.model import ExtractedEvent, Rsvp
from shobodan_bot.processor import Deps, process_batch
from shobodan_bot.repo import Repo

TODAY = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=JST)


def ex(**kw) -> ExtractedEvent:
    base = dict(event_key=None, status="active", postponed_to=None, series=None, title=None,
                date=None, meeting_time=None, end=None, meeting_place=None, timeline=[],
                belongings=[], notes=[], rsvp=None, unknown_fields=[])
    base.update(kw)
    return ExtractedEvent(**base)


def fixed(extraction):
    return lambda texts, today, existing: extraction


class FakeCalendar:
    def __init__(self):
        self.inserted, self.patched, self.deleted = [], [], []
        self.gone, self.fail_titles, self.auth_expired, self.n = set(), set(), False, 0

    def raise_on_title(self, title):
        self.fail_titles.add(title)

    def upsert(self, event_id, body):
        if self.auth_expired:
            raise GoogleAuthExpired("x")
        if any(t in body["summary"] for t in self.fail_titles):
            raise RuntimeError("boom")
        if event_id is None:
            self.n += 1
            self.inserted.append(body)
            return f"g{self.n}"
        if event_id in self.gone:
            return None
        self.patched.append((event_id, body))
        return event_id

    def delete(self, event_id):
        self.deleted.append(event_id)


@pytest.fixture
def deps(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
    with mock_aws():
        table = boto3.resource("dynamodb").create_table(
            TableName="t", KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST")
        yield Deps(repo=Repo(table), calendar=FakeCalendar(), extract=fixed(Extraction(False, [])),
                   group_name="○○分団")


@pytest.fixture
def saved_record(deps):
    r = make_record(id="s1", title="秋季訓練", date=date(2026, 12, 6), meeting_time=time(8, 30),
                    gcal_event_id="gev1", sources=[(NOW, "元")])
    deps.repo.save_event(r)
    return r


@pytest.fixture
def saved_record_with_rsvp(deps):
    r = make_record(id="s2", title="秋季訓練", date=date(2026, 12, 6), gcal_event_id="gev2",
                    rsvp=Rsvp(True, date(2026, 11, 25)), gcal_rsvp_event_id="grs2", sources=[(NOW, "元")])
    deps.repo.save_event(r)
    return r


def test_new_event_creates_calendar_and_rsvp(deps):
    deps.extract = fixed(Extraction(True, [ex(title="秋季訓練", date=date(2026, 12, 6), meeting_time=time(8, 30),
        meeting_place="○○公民館前", belongings=["a", "b", "c", "d"], rsvp=Rsvp(True, date(2026, 12, 2)))]))
    msg = process_batch(deps, [(NOW, "原文")], TODAY)
    assert msg == "📅 登録しました: 12/6(日) 8:30 秋季訓練 @○○公民館前 / 持ち物4点 / 【要返信】12/2締切"
    assert len(deps.calendar.inserted) == 2
    rsvp = deps.calendar.inserted[1]
    assert rsvp["summary"] == "【要返信】秋季訓練の参加可否(12/2締切)"
    assert rsvp["start"] == {"date": "2026-12-02"}
    rec = deps.repo.list_relevant_events(TODAY)[0]
    assert rec.gcal_event_id == "g1" and rec.gcal_rsvp_event_id == "g2"


def test_followup_updates_existing(deps, saved_record):
    deps.extract = fixed(Extraction(True, [ex(event_key=saved_record.id, belongings=["水筒"])]))
    msg = process_batch(deps, [(NOW, "水筒も")], TODAY)
    assert msg == "🔁 更新: 『秋季訓練(12/6)』 持ち物に「水筒」を追加"
    assert deps.calendar.inserted == []
    assert deps.calendar.patched[0][0] == "gev1"


def test_unknown_event_key_treated_as_new(deps):
    deps.extract = fixed(Extraction(True, [ex(event_key="nope", title="X", date=date(2026, 12, 6))]))
    assert process_batch(deps, [(NOW, "t")], TODAY) == "📅 登録しました: 12/6(日) X"
    assert len(deps.calendar.inserted) == 1


def test_partial_failure_continues(deps):
    deps.calendar.raise_on_title("B")
    deps.extract = fixed(Extraction(True, [ex(title="A", date=date(2026, 12, 6)), ex(title="B", date=date(2026, 12, 7))]))
    lines = process_batch(deps, [(NOW, "t")], TODAY).splitlines()
    assert lines[0].startswith("📅") and lines[1] == "⚠️ 『B』の登録に失敗しました"


def test_auth_expired_propagates(deps):
    deps.calendar.auth_expired = True
    deps.extract = fixed(Extraction(True, [ex(title="A", date=date(2026, 12, 6))]))
    with pytest.raises(GoogleAuthExpired):
        process_batch(deps, [(NOW, "t")], TODAY)


def test_cancel_removes_rsvp_event(deps, saved_record_with_rsvp):
    deps.extract = fixed(Extraction(True, [ex(event_key=saved_record_with_rsvp.id, status="cancelled")]))
    msg = process_batch(deps, [(NOW, "中止")], TODAY)
    assert deps.calendar.deleted == ["grs2"]
    assert deps.calendar.patched[0][1]["summary"] == "【中止】秋季訓練"
    assert msg == "🔁 更新: 『秋季訓練(12/6)』 中止"


def test_shared_deadline_makes_one_rsvp_event(deps):
    r = Rsvp(True, date(2026, 12, 20))
    deps.extract = fixed(Extraction(True, [ex(title="年末夜警(1/2日目)", date=date(2026, 12, 29), rsvp=r),
                                          ex(title="年末夜警(2/2日目)", date=date(2026, 12, 30), rsvp=r)]))
    msg = process_batch(deps, [(NOW, "t")], TODAY)
    rsvp_bodies = [b for b in deps.calendar.inserted if b["summary"].startswith("【要返信】")]
    assert len(rsvp_bodies) == 1
    assert rsvp_bodies[0]["summary"] == "【要返信】年末夜警(1/2日目)ほか1件の参加可否(12/20締切)"
    assert len(msg.splitlines()) == 2


def test_not_notice(deps):
    deps.extract = fixed(Extraction(False, []))
    assert process_batch(deps, [(NOW, "雑談")], TODAY) == "消防団の連絡として読み取れませんでした"


def test_missing_date_saved_not_registered(deps):
    deps.extract = fixed(Extraction(True, [ex(title="新年会")]))
    assert process_batch(deps, [(NOW, "t")], TODAY) == "⚠️ 日時が読み取れませんでした: 新年会"
    assert deps.calendar.inserted == []
    assert [r.title for r in deps.repo.list_relevant_events(TODAY)] == ["新年会"]


def test_deleted_in_calendar_not_recreated(deps, saved_record):
    deps.calendar.gone.add("gev1")
    deps.extract = fixed(Extraction(True, [ex(event_key=saved_record.id, belongings=["水筒"])]))
    msg = process_batch(deps, [(NOW, "t")], TODAY)
    assert msg == "⚠️ 『秋季訓練』はカレンダーで削除されているため更新しませんでした"
    assert deps.calendar.inserted == []
    assert deps.repo.list_relevant_events(TODAY) == []


def test_year_rollover_for_january(deps):
    deps.extract = fixed(Extraction(True, [ex(title="出初式", date=date(2026, 1, 5))]))
    msg = process_batch(deps, [(NOW, "t")], date(2026, 12, 10))
    assert msg.startswith("📅 登録しました: 1/5(火) 出初式")
    assert deps.calendar.inserted[0]["start"] == {"date": "2027-01-05"}


def test_unknown_fields_suffix(deps):
    deps.extract = fixed(Extraction(True, [ex(title="点検", date=date(2026, 12, 14), meeting_time=time(8, 0),
                                              unknown_fields=["end", "meeting_place"])]))
    assert process_batch(deps, [(NOW, "t")], TODAY) == \
        "📅 登録しました: 12/14(月) 8:00 点検 ⚠️ 終了時刻・集合場所は不明"


def test_batch_texts_joined_into_one_source(deps):
    deps.extract = fixed(Extraction(True, [ex(title="訓練", date=date(2026, 12, 6))]))
    process_batch(deps, [(NOW, "その1"), (NOW, "その2")], TODAY)
    rec = deps.repo.list_relevant_events(TODAY)[0]
    assert [t for _, t in rec.sources] == ["その1\nその2"]


def test_deadline_change_detaches_from_shared_rsvp(deps):
    a = make_record(id="a", title="A", date=date(2026, 12, 6), gcal_event_id="ga",
                    rsvp=Rsvp(True, date(2026, 12, 1)), gcal_rsvp_event_id="grs", sources=[(NOW, "元")])
    b = make_record(id="b", title="B", date=date(2026, 12, 7), gcal_event_id="gb",
                    rsvp=Rsvp(True, date(2026, 12, 1)), gcal_rsvp_event_id="grs", sources=[(NOW, "元")])
    deps.repo.save_event(a)
    deps.repo.save_event(b)
    deps.extract = fixed(Extraction(True, [ex(event_key="a", status=None, rsvp=Rsvp(True, date(2026, 12, 3)))]))
    process_batch(deps, [(NOW, "Aの締切は12/3に延長")], TODAY)
    old = [body for eid, body in deps.calendar.patched if eid == "grs"]
    assert old[-1]["summary"] == "【要返信】Bの参加可否(12/1締切)"
    assert old[-1]["start"] == {"date": "2026-12-01"}
    new = [body for body in deps.calendar.inserted if body["summary"].startswith("【要返信】")]
    assert new[0]["summary"] == "【要返信】Aの参加可否(12/3締切)"
    assert deps.repo.get_event("b").gcal_rsvp_event_id == "grs"
    assert deps.repo.get_event("a").gcal_rsvp_event_id not in (None, "grs")


def test_calendar_access_denied_propagates(deps):
    from shobodan_bot.gcal_client import CalendarAccessDenied

    class Denied(FakeCalendar):
        def upsert(self, event_id, body):
            raise CalendarAccessDenied()
    deps.calendar = Denied()
    deps.extract = fixed(Extraction(True, [ex(title="A", date=date(2026, 12, 6))]))
    with pytest.raises(CalendarAccessDenied):
        process_batch(deps, [(NOW, "t")], TODAY)
