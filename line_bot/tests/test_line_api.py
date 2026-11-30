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
