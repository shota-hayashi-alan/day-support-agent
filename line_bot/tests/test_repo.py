from datetime import date, datetime, time

import boto3
import pytest
from conftest import make_record
from moto import mock_aws
from shobodan_bot.line_api import JST
from shobodan_bot.model import Rsvp
from shobodan_bot.repo import Repo

NOW = datetime(2026, 11, 30, 9, 0, tzinfo=JST)


def make_table():
    ddb = boto3.resource("dynamodb", region_name="ap-northeast-1")
    return ddb.create_table(TableName="t", KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                            BillingMode="PAY_PER_REQUEST")


@pytest.fixture
def repo(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
    with mock_aws():
        yield Repo(make_table())


def test_claim_webhook_only_once(repo):
    assert repo.claim_webhook("e1", NOW) is True
    assert repo.claim_webhook("e1", NOW) is False


def test_buffer_and_drain_in_order(repo):
    repo.buffer_message("U", datetime(2026, 11, 30, 9, 0, 5, tzinfo=JST), "B", "t2")
    repo.buffer_message("U", datetime(2026, 11, 30, 9, 0, 1, tzinfo=JST), "A", "t1")
    repo.buffer_message("OTHER", NOW, "Z", "t3")
    got = repo.drain_pending("U")
    assert [t for _, t, _ in got] == ["A", "B"]
    assert got[0][2] == "t1" and got[0][0] == datetime(2026, 11, 30, 9, 0, 1, tzinfo=JST)
    assert repo.drain_pending("U") == []
    assert len(repo.drain_pending("OTHER")) == 1


def test_event_roundtrip_and_relevance(repo):
    old = make_record(id="old", date=date(2026, 11, 1))
    new = make_record(id="new", date=date(2026, 12, 6), meeting_time=time(8, 30), end=time(11, 0),
                      meeting_place="公民館", timeline=[("09:00", "放水")], belongings=["活動服"],
                      notes=["雨天座学"], rsvp=Rsvp(True, date(2026, 11, 25)), unknown_fields=["end"],
                      sources=[(NOW, "原文")], gcal_event_id="g1", gcal_rsvp_event_id="g2",
                      moved_from=date(2026, 11, 30), series="訓練")
    tbd = make_record(id="tbd", date=None)
    gone = make_record(id="gone", date=date(2026, 12, 7), deleted_in_calendar=True)
    for r in (old, new, tbd, gone):
        repo.save_event(r)
    assert {r.id for r in repo.list_relevant_events(date(2026, 11, 30))} == {"new", "tbd"}
    assert repo.get_event("new") == new
    assert repo.get_event("missing") is None


def test_lock_is_exclusive_until_released_or_expired(repo):
    assert repo.acquire_lock("U", NOW, ttl_seconds=300) is True
    assert repo.acquire_lock("U", NOW, ttl_seconds=300) is False
    repo.release_lock("U")
    assert repo.acquire_lock("U", NOW, ttl_seconds=300) is True
    later = NOW.replace(minute=NOW.minute + 6)
    assert repo.acquire_lock("U", later, ttl_seconds=300) is True  # 期限切れのロックは取れる


def test_group_binding_flow(repo):
    assert repo.get_bound_group() is None
    repo.set_pending_group("G1", "濃南分団")
    assert repo.get_pending_group() == ("G1", "濃南分団")
    assert repo.bind_pending_group() == ("G1", "濃南分団")
    assert repo.get_bound_group() == ("G1", "濃南分団")
    assert repo.get_pending_group() is None
    repo.unbind_group()
    assert repo.get_bound_group() is None


def test_bind_without_pending_returns_none(repo):
    assert repo.bind_pending_group() is None


def test_buffer_keeps_origin(repo):
    repo.buffer_message("U", NOW, "A", "t1")
    repo.buffer_message("U", NOW.replace(second=1), "B", "", origin="group")
    assert [p.origin for p in repo.list_pending("U")] == ["user", "group"]
