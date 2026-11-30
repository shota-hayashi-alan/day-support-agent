"""DynamoDB: イベント記録、受信バッファ、Webhookの重複排除。テーブルは pk(文字列)のみ、TTL属性は ttl。"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .model import EventRecord, Rsvp


def _ttl(now: datetime, days: int) -> int:
    return int((now + timedelta(days=days)).timestamp())


def _d(v: str | None) -> date | None:
    return date.fromisoformat(v) if v else None


def _t(v: str | None) -> time | None:
    return time.fromisoformat(v) if v else None


def _iso(v) -> str | None:
    return v.isoformat() if v is not None else None


def record_to_json(r: EventRecord) -> str:
    return json.dumps({
        "id": r.id, "status": r.status, "postponed_to": _iso(r.postponed_to), "series": r.series,
        "title": r.title, "date": _iso(r.date), "meeting_time": _iso(r.meeting_time), "end": _iso(r.end),
        "meeting_place": r.meeting_place, "timeline": [list(x) for x in r.timeline],
        "belongings": r.belongings, "notes": r.notes,
        "rsvp": None if r.rsvp is None else {"required": r.rsvp.required, "deadline": _iso(r.rsvp.deadline)},
        "unknown_fields": r.unknown_fields,
        "sources": [[when.isoformat(), text] for when, text in r.sources],
        "gcal_event_id": r.gcal_event_id, "gcal_rsvp_event_id": r.gcal_rsvp_event_id,
        "moved_from": _iso(r.moved_from), "deleted_in_calendar": r.deleted_in_calendar,
    }, ensure_ascii=False)


def record_from_json(s: str) -> EventRecord:
    d = json.loads(s)
    rsvp = d.get("rsvp")
    return EventRecord(
        id=d["id"], status=d["status"], postponed_to=_d(d.get("postponed_to")), series=d.get("series"),
        title=d["title"], date=_d(d.get("date")), meeting_time=_t(d.get("meeting_time")), end=_t(d.get("end")),
        meeting_place=d.get("meeting_place"), timeline=[tuple(x) for x in d.get("timeline", [])],
        belongings=d.get("belongings", []), notes=d.get("notes", []),
        rsvp=None if rsvp is None else Rsvp(rsvp["required"], _d(rsvp.get("deadline"))),
        unknown_fields=d.get("unknown_fields", []),
        sources=[(datetime.fromisoformat(w), t) for w, t in d.get("sources", [])],
        gcal_event_id=d.get("gcal_event_id"), gcal_rsvp_event_id=d.get("gcal_rsvp_event_id"),
        moved_from=_d(d.get("moved_from")), deleted_in_calendar=d.get("deleted_in_calendar", False))


@dataclass(frozen=True)
class Pending:
    pk: str
    received_at: datetime
    text: str
    reply_token: str
    origin: str = "user"


class Repo:
    def __init__(self, table):
        self.table = table

    def _scan_prefix(self, prefix: str) -> list[dict]:
        from boto3.dynamodb.conditions import Attr
        items, kwargs = [], {"FilterExpression": Attr("pk").begins_with(prefix), "ConsistentRead": True}
        while True:
            resp = self.table.scan(**kwargs)
            items += resp.get("Items", [])
            if "LastEvaluatedKey" not in resp:
                return items
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def claim_webhook(self, webhook_event_id: str, now: datetime) -> bool:
        """初めて見るWebhookイベントならTrue。LINEの再送による二重処理を防ぐ。"""
        from botocore.exceptions import ClientError
        try:
            self.table.put_item(Item={"pk": f"WEBHOOK#{webhook_event_id}", "ttl": _ttl(now, 7)},
                                ConditionExpression="attribute_not_exists(pk)")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def buffer_message(self, owner: str, received_at: datetime, text: str, reply_token: str,
                       origin: str = "user") -> None:
        self.table.put_item(Item={
            "pk": f"PENDING#{owner}#{received_at.isoformat()}#{uuid.uuid4().hex}",
            "received_at": received_at.isoformat(), "text": text, "reply_token": reply_token,
            "origin": origin, "ttl": _ttl(received_at, 1)})

    # --- 自動登録の対象グループ(招待されたら「候補」、本人が「登録」と送ったら確定) ---
    def _get_group(self, key: str) -> tuple[str, str] | None:
        it = self.table.get_item(Key={"pk": key}, ConsistentRead=True).get("Item")
        return (it["group_id"], it.get("name", "")) if it else None

    def set_pending_group(self, group_id: str, name: str) -> None:
        self.table.put_item(Item={"pk": "CONFIG#pending_group", "group_id": group_id, "name": name})

    def get_pending_group(self) -> tuple[str, str] | None:
        return self._get_group("CONFIG#pending_group")

    def get_bound_group(self) -> tuple[str, str] | None:
        return self._get_group("CONFIG#group")

    def bind_pending_group(self) -> tuple[str, str] | None:
        pending = self.get_pending_group()
        if pending is None:
            return None
        self.table.put_item(Item={"pk": "CONFIG#group", "group_id": pending[0], "name": pending[1]})
        self.table.delete_item(Key={"pk": "CONFIG#pending_group"})
        return pending

    def unbind_group(self) -> None:
        self.table.delete_item(Key={"pk": "CONFIG#group"})

    def acquire_lock(self, owner: str, now: datetime, ttl_seconds: int) -> bool:
        """処理用Lambdaを1つずつ動かすためのロック。期限切れのロックは取り直せる。"""
        from botocore.exceptions import ClientError
        now_ts = int(now.timestamp())
        try:
            self.table.put_item(
                Item={"pk": f"LOCK#{owner}", "expires_at": now_ts + ttl_seconds, "ttl": now_ts + 86400},
                ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
                ExpressionAttributeValues={":now": now_ts})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def release_lock(self, owner: str) -> None:
        self.table.delete_item(Key={"pk": f"LOCK#{owner}"})

    def release_webhook(self, webhook_event_id: str) -> None:
        """受信処理に失敗したとき、LINEの再送を受け付け直せるように記録を消す。"""
        self.table.delete_item(Key={"pk": f"WEBHOOK#{webhook_event_id}"})

    def list_pending(self, owner: str) -> list["Pending"]:
        """溜まっている受信メッセージを受信順に返す(消さない)。"""
        items = self._scan_prefix(f"PENDING#{owner}#")
        out = [Pending(it["pk"], datetime.fromisoformat(it["received_at"]), it["text"], it["reply_token"],
                       it.get("origin", "user")) for it in items]
        return sorted(out, key=lambda p: p.received_at)

    def delete_pending(self, pending: list["Pending"]) -> None:
        for p in pending:
            self.table.delete_item(Key={"pk": p.pk})

    def drain_pending(self, owner: str) -> list[tuple[datetime, str, str]]:
        """溜まっている受信メッセージを受信順に取り出して消す。"""
        pending = self.list_pending(owner)
        self.delete_pending(pending)
        return [(p.received_at, p.text, p.reply_token) for p in pending]

    def save_event(self, rec: EventRecord) -> None:
        self.table.put_item(Item={"pk": f"EVENT#{rec.id}", "data": record_to_json(rec)})

    def get_event(self, id: str) -> EventRecord | None:
        it = self.table.get_item(Key={"pk": f"EVENT#{id}"}).get("Item")
        return record_from_json(it["data"]) if it else None

    def list_relevant_events(self, today: date) -> list[EventRecord]:
        """照合候補: 日付が今日-7日以降か日付未定のもの。カレンダーで削除済みは除く。"""
        lo = today - timedelta(days=7)
        recs = [record_from_json(it["data"]) for it in self._scan_prefix("EVENT#")]
        recs = [r for r in recs if not r.deleted_in_calendar and (r.date is None or r.date >= lo)]
        return sorted(recs, key=lambda r: (r.date or date.max, r.title))
