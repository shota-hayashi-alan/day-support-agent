"""LINE Messaging API: 署名検証、受信イベントの抽出、返信。"""
from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
API = "https://api.line.me/v2/bot/message"
MAX_TEXT = 5000


@dataclass(frozen=True)
class Incoming:
    webhook_event_id: str
    text: str | None  # テキスト以外(スタンプ・画像・投票など)は None
    reply_token: str
    received_at: datetime
    origin: str = "user"  # "user": 本人との1対1トーク / "group": 登録した消防団グループ


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature or "")


def parse_events(payload: dict, owner_user_id: str, group_id: str | None = None) -> list[Incoming]:
    """本人との1対1トークと、登録済みのグループ(group_id)のメッセージだけを取り出す。"""
    out = []
    for ev in payload.get("events", []):
        src = ev.get("source", {})
        if ev.get("type") != "message":
            continue
        if src.get("type") == "user" and src.get("userId") == owner_user_id:
            origin = "user"
        elif group_id and src.get("type") == "group" and src.get("groupId") == group_id:
            origin = "group"
        else:
            continue
        msg = ev.get("message", {})
        text = msg.get("text") if msg.get("type") == "text" else None
        out.append(Incoming(
            webhook_event_id=ev["webhookEventId"],
            text=text,
            reply_token=ev.get("replyToken", "") if origin == "user" else "",  # グループには返信しない
            received_at=datetime.fromtimestamp(ev["timestamp"] / 1000, JST),
            origin=origin,
        ))
    return out


def parse_joins(payload: dict) -> list[str]:
    """Botがグループに招待されたときの groupId を返す。"""
    return [ev["source"]["groupId"] for ev in payload.get("events", [])
            if ev.get("type") == "join" and ev.get("source", {}).get("type") == "group"]


class LineClient:
    def __init__(self, access_token: str, http=None):
        if http is None:
            import requests
            http = requests
        self.http = http
        self.headers = {"Authorization": f"Bearer {access_token}",
                        "Content-Type": "application/json"}

    @staticmethod
    def _messages(text: str) -> list[dict]:
        return [{"type": "text", "text": text[:MAX_TEXT]}]

    def reply(self, reply_token: str, text: str) -> bool:
        """返信する。reply tokenの期限切れ等(400)ならFalse。"""
        r = self.http.post(f"{API}/reply", headers=self.headers, timeout=10,
                           json={"replyToken": reply_token, "messages": self._messages(text)})
        if r.status_code == 400:
            return False
        r.raise_for_status()
        return True

    def group_name(self, group_id: str) -> str:
        r = self.http.get(f"https://api.line.me/v2/bot/group/{group_id}/summary",
                          headers=self.headers, timeout=10)
        r.raise_for_status()
        return r.json().get("groupName", "")

    def push(self, user_id: str, text: str) -> None:
        r = self.http.post(f"{API}/push", headers=self.headers, timeout=10,
                           json={"to": user_id, "messages": self._messages(text)})
        r.raise_for_status()
