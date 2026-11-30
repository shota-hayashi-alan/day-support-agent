from __future__ import annotations

TS = 1764460800000  # 2025-11-30T00:00:00Z


def msg_event(user_id: str, mtype: str, text: str | None, eid: str = "e1") -> dict:
    message = {"id": "m-" + eid, "type": mtype}
    if text is not None:
        message["text"] = text
    return {
        "type": "message",
        "webhookEventId": eid,
        "timestamp": TS,
        "replyToken": "rt-" + eid,
        "source": {"type": "user", "userId": user_id},
        "message": message,
    }


def make_record(**kw):
    from shobodan_bot.model import EventRecord
    base = dict(id="r1", status="active", postponed_to=None, series=None, title="訓練", date=None,
                meeting_time=None, end=None, meeting_place=None, timeline=[], belongings=[], notes=[],
                rsvp=None, unknown_fields=[], sources=[])
    base.update(kw)
    return EventRecord(**base)
