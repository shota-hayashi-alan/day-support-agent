"""AWS Lambdaの入口。

- receiver_handler: 関数URLでLINEのWebhookを受ける。検証・本人確認・重複排除をして受信バッファに入れ、
  処理用Lambdaを非同期で起動して、すぐ200を返す。
- worker_handler: ロックで1つずつ動く。少し待ってから溜まった連絡をまとめて処理し、LINEに返信する。
"""
from __future__ import annotations

import base64
import functools
import json
import logging
import time
from datetime import date, datetime
from typing import Callable

from .config import Settings, load_settings
from .gcal_client import CalendarAccessDenied, GoogleAuthExpired
from .line_api import JST, parse_events, parse_joins, verify_signature
from .repo import Repo

NOT_NOTICE = "消防団の連絡として読み取れませんでした"  # processor.NOT_NOTICE と同じ(重い import を避けるため)

log = logging.getLogger()
log.setLevel(logging.INFO)

BATCH_WAIT_SECONDS = 10
LOCK_TTL_SECONDS = 330  # Lambdaのタイムアウト(300秒)より少し長く
LOCK_POLL_SECONDS = 3
GIVE_UP_MARGIN_MS = 60_000
NON_TEXT = "テキストのみ対応です。投票の場合は告知文を転送してください"
AUTH_EXPIRED = "⚠️ Googleの認証に失敗しました。READMEの「サービスアカウント鍵の再登録」を参照してください"
NO_CALENDAR_ACCESS = ("⚠️ Googleカレンダーにアクセスできません。カレンダーをサービスアカウントに"
                      "「予定の変更」権限で共有しているか、カレンダーIDが正しいかを確認してください")
REGISTER_WORD, UNREGISTER_WORD = "登録", "解除"
GROUP_PREFIX = "🚒 グループの投稿から\n"
UNEXPECTED = "⚠️ 処理中にエラーが発生しました。少し時間をおいて、もう一度転送してください"


class App:
    """依存のまとめ。AWSの部品は重いので、初めて使うときに作る(受信用Lambdaの起動を速くするため)。"""

    def __init__(self, settings: Settings, repo: Repo | None = None, line=None, lambda_client=None,
                 process: Callable[[list[tuple[datetime, str]], date], str] | None = None, *,
                 make_repo: Callable[[], Repo] | None = None, make_lambda: Callable[[], object] | None = None):
        self.settings, self.line, self.process = settings, line, process
        self._repo, self._lambda = repo, lambda_client
        self._make_repo, self._make_lambda = make_repo, make_lambda

    @property
    def repo(self) -> Repo:
        if self._repo is None:
            self._repo = self._make_repo()
        return self._repo

    @property
    def lambda_client(self):
        if self._lambda is None:
            self._lambda = self._make_lambda()
        return self._lambda


@functools.cache
def _build_deps() -> App:
    import boto3

    from .line_api import LineClient

    s = load_settings()
    app: App

    def process(texts, today):
        # AI・Googleの部品は処理用Lambdaでだけ読み込む(受信用Lambdaの起動を速くしてLINEのタイムアウトを避ける)
        from . import extract as extract_mod
        from .gcal_client import Calendar
        from .processor import Deps, process_batch
        client = extract_mod.build_client(s.anthropic_api_key)
        extract = extract_mod.extract
        calendar = Calendar.from_service_account(s.google_service_account_json, s.calendar_id)
        deps = Deps(repo=app.repo, calendar=calendar, group_name=s.group_name,
                    extract=functools.partial(extract, client, s.claude_model))
        return process_batch(deps, texts, today)

    app = App(settings=s, line=LineClient(s.line_access_token), process=process,
              make_repo=lambda: Repo(boto3.resource("dynamodb").Table(s.table_name)),
              make_lambda=lambda: boto3.client("lambda"))
    return app


def _reset_caches() -> None:
    """SSMの値を次回読み直す(鍵の再登録後、デプロイし直さなくても効くように)。"""
    from . import config
    config._cache = None
    _build_deps.cache_clear()


def receiver_handler(event: dict, context) -> dict:
    app = _build_deps()
    raw = event.get("body") or ""
    body = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if not verify_signature(body, headers.get("x-line-signature", ""), app.settings.line_channel_secret):
        return {"statusCode": 401}

    payload = json.loads(body or b"{}")
    owner = app.settings.owner_user_id
    for group_id in parse_joins(payload):
        _on_join(app, group_id)
    bound = app.repo.get_bound_group() if payload.get("events") else None

    wake_worker = False
    for inc in parse_events(payload, owner, group_id=bound[0] if bound else None):
        if not app.repo.claim_webhook(inc.webhook_event_id, inc.received_at):
            # LINEの再送。前回は保存まで済んで処理用Lambdaの起動に失敗した可能性があるので起こし直す
            # (溜まっていなければ処理用Lambdaは何もせず終わる)
            wake_worker = wake_worker or inc.text is not None
            continue
        if inc.text is None:
            if inc.origin == "user":  # グループのスタンプや画像には反応しない
                try:
                    app.line.reply(inc.reply_token, NON_TEXT)
                except Exception:
                    log.exception("non-text notice reply failed")
            continue
        if inc.origin == "user" and inc.text.strip() in (REGISTER_WORD, UNREGISTER_WORD):
            _on_command(app, inc)
            continue
        try:
            app.repo.buffer_message(owner, inc.received_at, inc.text, inc.reply_token, origin=inc.origin)
        except Exception:
            app.repo.release_webhook(inc.webhook_event_id)  # 再送で受け直せるようにする
            raise
        wake_worker = True
    if wake_worker:
        app.lambda_client.invoke(FunctionName=app.settings.worker_function_name,
                                 InvocationType="Event", Payload=b"{}")
    return {"statusCode": 200}


def _on_join(app: App, group_id: str) -> None:
    """グループに招待されたら候補として覚え、本人に確認を求める(グループには何も書かない)。"""
    try:
        name = app.line.group_name(group_id)
    except Exception:
        log.exception("group summary failed")
        name = ""
    app.repo.set_pending_group(group_id, name)
    label = f"「{name}」" if name else "グループ"
    app.line.push(app.settings.owner_user_id,
                  f"{label}に参加しました。このグループの連絡を自動でカレンダーに登録するには、"
                  f"このトークで「{REGISTER_WORD}」と送ってください。")


def _on_command(app: App, inc) -> None:
    if inc.text.strip() == REGISTER_WORD:
        bound = app.repo.bind_pending_group()
        msg = (f"✅「{bound[1] or 'グループ'}」の連絡を自動でカレンダーに登録します。"
               f"止めるときは「{UNREGISTER_WORD}」と送ってください。") if bound else \
              "登録できるグループがありません。先にBotをグループに招待してください。"
    else:
        app.repo.unbind_group()
        msg = "グループの自動登録を解除しました。転送した連絡は今までどおり登録します。"
    _send(app, inc.reply_token, msg)


def _send(app: App, reply_token: str, text: str) -> None:
    try:
        if app.line.reply(reply_token, text):
            return
    except Exception:
        log.exception("reply failed; falling back to push")
    app.line.push(app.settings.owner_user_id, text)


def _remaining_ms(context) -> int:
    return context.get_remaining_time_in_millis() if context is not None else 10**9


def worker_handler(event: dict, context) -> None:
    app = _build_deps()
    owner = app.settings.owner_user_id
    time.sleep(BATCH_WAIT_SECONDS)  # 続けて転送された連絡を1回にまとめる
    # 処理用Lambdaが同時に動いても、ロックで1つずつ処理する(新規アカウントでは同時実行数の予約ができないため)
    while not app.repo.acquire_lock(owner, datetime.now(JST), LOCK_TTL_SECONDS):
        if _remaining_ms(context) < GIVE_UP_MARGIN_MS:
            return  # 自分の分は、ロックを持っている処理が続けて拾う
        time.sleep(LOCK_POLL_SECONDS)
    try:
        # 処理中に届いた連絡も、ロックを持っている間に続けて処理する
        while True:
            pending = app.repo.list_pending(owner)
            if not pending:
                return
            _process_pending(app, pending)
    finally:
        app.repo.release_lock(owner)


def _process_pending(app: App, pending) -> None:
    # 処理が終わるまで受信バッファは消さない(途中でタイムアウトしても、次回まとめて処理し直せる)
    owner = app.settings.owner_user_id
    texts = [(p.received_at, p.text) for p in pending]
    try:
        message = app.process(texts, datetime.now(JST).date())
    except GoogleAuthExpired:
        log.exception("google auth expired")
        app.repo.delete_pending(pending)
        _reset_caches()
        app.line.push(owner, AUTH_EXPIRED)
        return
    except CalendarAccessDenied:
        log.exception("calendar not accessible")
        app.repo.delete_pending(pending)
        app.line.push(owner, NO_CALENDAR_ACCESS)
        return
    except Exception:
        log.exception("processing failed")
        app.repo.delete_pending(pending)
        app.line.push(owner, UNEXPECTED)
        return
    app.repo.delete_pending(pending)
    user_items = [p for p in pending if p.origin == "user"]
    if user_items:  # 転送してくれた連絡には、結果を必ず返信する
        _send(app, user_items[-1].reply_token, message)
    elif message != NOT_NOTICE:  # グループの投稿は、消防団の連絡だったときだけ本人に知らせる
        app.line.push(owner, GROUP_PREFIX + message)
