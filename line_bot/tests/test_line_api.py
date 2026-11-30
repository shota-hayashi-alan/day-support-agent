import base64
import hashlib
import hmac

from conftest import msg_event
from shobodan_bot.line_api import parse_events, verify_signature


def test_verify_signature_accepts_valid():
    body = b'{"events":[]}'
    sig = base64.b64encode(hmac.new(b"sec", body, hashlib.sha256).digest()).decode()
    assert verify_signature(body, sig, "sec") is True
    assert verify_signature(body, sig, "other") is False


def test_verify_signature_rejects_garbage():
    assert verify_signature(b"x", "", "sec") is False


def test_parse_events_keeps_only_owner_messages():
    payload = {"events": [
        msg_event("U_OWNER", "text", "訓練です", eid="e1"),
        msg_event("U_OTHER", "text", "x", eid="e2"),
        {**msg_event("U_OWNER", "text", "y", eid="e3"),
         "source": {"type": "group", "groupId": "G", "userId": "U_OWNER"}},
        {"type": "follow", "source": {"type": "user", "userId": "U_OWNER"}, "webhookEventId": "e4"},
    ]}
    got = parse_events(payload, "U_OWNER")
    assert [i.webhook_event_id for i in got] == ["e1"]
    assert got[0].text == "訓練です"
    assert got[0].reply_token == "rt-e1"
    assert got[0].received_at.utcoffset().total_seconds() == 9 * 3600


def test_parse_events_non_text_has_none_text():
    got = parse_events({"events": [msg_event("U_OWNER", "sticker", None, eid="e5")]}, "U_OWNER")
    assert got[0].text is None


from conftest import group_msg_event, join_event
from shobodan_bot.line_api import LineClient, parse_joins


def test_parse_events_includes_bound_group_messages_from_anyone():
    payload = {"events": [
        group_msg_event("G_FIRE", "U_LEADER", "text", "12/6訓練です", eid="g1"),
        group_msg_event("G_OTHER", "U_LEADER", "text", "別グループ", eid="g2"),
        msg_event("U_OWNER", "text", "転送", eid="e1"),
    ]}
    got = parse_events(payload, "U_OWNER", group_id="G_FIRE")
    assert [(i.webhook_event_id, i.origin) for i in got] == [("g1", "group"), ("e1", "user")]


def test_parse_events_without_bound_group_ignores_groups():
    payload = {"events": [group_msg_event("G_FIRE", "U_LEADER", "text", "x", eid="g1")]}
    assert parse_events(payload, "U_OWNER", group_id=None) == []


def test_parse_joins():
    payload = {"events": [join_event("G_FIRE"), msg_event("U_OWNER", "text", "x")]}
    assert parse_joins(payload) == ["G_FIRE"]


def test_group_name_lookup():
    class Resp:
        status_code = 200
        def json(self):
            return {"groupId": "G", "groupName": "濃南分団1部2班"}
        def raise_for_status(self):
            pass

    class Http:
        def get(self, url, headers, timeout):
            assert url.endswith("/v2/bot/group/G/summary")
            return Resp()
    assert LineClient("tok", http=Http()).group_name("G") == "濃南分団1部2班"
