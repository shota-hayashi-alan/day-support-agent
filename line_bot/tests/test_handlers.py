import base64
import hashlib
import hmac
import json
from datetime import datetime

import boto3
import pytest
from conftest import msg_event
from moto import mock_aws
from shobodan_bot import handlers
from shobodan_bot.config import Settings
from shobodan_bot.gcal_client import GoogleAuthExpired
from shobodan_bot.line_api import JST
from shobodan_bot.repo import Repo

SECRET = "sec"
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=JST)


def sign(body: bytes) -> str:
    return base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()


def payload(events) -> bytes:
    return json.dumps({"destination": "x", "events": events}).encode()


def url_event(body: bytes, sig: str, b64: bool = False) -> dict:
    return {"headers": {"x-line-signature": sig},
            "body": base64.b64encode(body).decode() if b64 else body.decode(),
            "isBase64Encoded": b64}


class FakeLine:
    def __init__(self):
        self.replies, self.pushes, self.reply_ok = [], [], True

    def reply(self, token, text):
        self.replies.append((token, text))
        return self.reply_ok

    def push(self, user, text):
        self.pushes.append((user, text))


class FakeLambda:
    def __init__(self):
        self.invocations = 0

    def invoke(self, FunctionName, InvocationType, Payload=b""):
        assert FunctionName == "worker" and InvocationType == "Event"
        self.invocations += 1


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
    monkeypatch.setattr(handlers.time, "sleep", lambda s: None)
    with mock_aws():
        table = boto3.resource("dynamodb").create_table(
            TableName="t", KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST")
        settings = Settings(line_channel_secret=SECRET, line_access_token="tok", anthropic_api_key="k",
                            google_service_account_json="{}",
                            owner_user_id="U_OWNER", calendar_id="primary", group_name="○○分団",
                            table_name="t", claude_model="m", worker_function_name="worker")
        a = handlers.App(settings=settings, repo=Repo(table), line=FakeLine(),
                         lambda_client=FakeLambda(), process=None)
        a.process_result, a.process_raises, a.processed = "ok", None, []

        def process(texts, today):
            a.processed.append(texts)
            if a.process_raises:
                raise a.process_raises
            return a.process_result
        a.process = process
        monkeypatch.setattr(handlers, "_build_deps", lambda: a)
        monkeypatch.setattr(handlers, "_reset_caches", lambda: None)
        yield a


def test_receiver_rejects_bad_signature(app):
    assert handlers.receiver_handler(url_event(b'{"events":[]}', sig="bad"), None)["statusCode"] == 401


def test_receiver_buffers_text_and_invokes_worker_once(app):
    body = payload([msg_event("U_OWNER", "text", "訓練", eid="e1"), msg_event("U_OWNER", "text", "持ち物", eid="e2")])
    assert handlers.receiver_handler(url_event(body, sig=sign(body), b64=True), None)["statusCode"] == 200
    assert len(app.repo.drain_pending("U_OWNER")) == 2
    assert app.lambda_client.invocations == 1


def test_receiver_ignores_redelivery(app):
    body = payload([msg_event("U_OWNER", "text", "訓練", eid="e1")])
    handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    assert len(app.repo.drain_pending("U_OWNER")) == 1  # 二重に溜まらない
    assert app.lambda_client.invocations == 2  # 再送時は処理用Lambdaを起こし直す(溜まっていなければ何もしない)


def test_receiver_ignores_other_users(app):
    body = payload([msg_event("U_OTHER", "text", "x", eid="e9")])
    assert handlers.receiver_handler(url_event(body, sig=sign(body)), None)["statusCode"] == 200
    assert app.lambda_client.invocations == 0


def test_receiver_non_text_replies_notice(app):
    body = payload([msg_event("U_OWNER", "sticker", None, eid="e3")])
    handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    assert app.line.replies[-1][1].startswith("テキストのみ対応です")
    assert app.lambda_client.invocations == 0


def test_worker_processes_batch_and_replies_with_last_token(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok1")
    app.repo.buffer_message("U_OWNER", NOW.replace(second=5), "持ち物", "tok2")
    app.process_result = "📅 登録しました: ..."
    handlers.worker_handler({}, None)
    assert [t for _, t in app.processed[0]] == ["訓練", "持ち物"]
    assert app.line.replies == [("tok2", "📅 登録しました: ...")]


def test_worker_empty_does_nothing(app):
    handlers.worker_handler({}, None)
    assert app.processed == [] and app.line.replies == [] and app.line.pushes == []


def test_worker_falls_back_to_push(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.line.reply_ok = False
    app.process_result = "📅 登録しました: ..."
    handlers.worker_handler({}, None)
    assert app.line.pushes == [("U_OWNER", "📅 登録しました: ...")]


def test_worker_auth_expired_pushes_notice(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.process_raises = GoogleAuthExpired()
    handlers.worker_handler({}, None)
    assert "Googleの認証に失敗しました" in app.line.pushes[-1][1]


def test_worker_unexpected_error_tells_user_to_resend(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.process_raises = RuntimeError("boom")
    handlers.worker_handler({}, None)
    assert "もう一度転送してください" in app.line.pushes[-1][1]


def test_worker_auth_expired_clears_cached_settings(app, monkeypatch):
    cleared = []
    monkeypatch.setattr(handlers, "_reset_caches", lambda: cleared.append(True))
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.process_raises = GoogleAuthExpired()
    handlers.worker_handler({}, None)
    assert cleared == [True]


def test_worker_keeps_messages_until_processed(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    seen = []
    app.process = lambda texts, today: seen.append(len(app.repo.list_pending("U_OWNER"))) or "ok"
    handlers.worker_handler({}, None)
    assert seen == [1]
    assert app.repo.list_pending("U_OWNER") == []


def test_worker_removes_messages_after_unexpected_error(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.process_raises = RuntimeError("boom")
    handlers.worker_handler({}, None)
    assert app.repo.list_pending("U_OWNER") == []


def test_receiver_redelivery_after_invoke_failure_invokes_again(app):
    body = payload([msg_event("U_OWNER", "text", "訓練", eid="e1")])
    calls = {"n": 0}
    orig = app.lambda_client.invoke

    def flaky(**kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("throttled")
        return orig(**kw)
    app.lambda_client.invoke = flaky
    with pytest.raises(RuntimeError):
        handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    assert calls["n"] == 2
    assert len(app.repo.list_pending("U_OWNER")) == 1


def test_receiver_buffer_failure_releases_claim(app, monkeypatch):
    body = payload([msg_event("U_OWNER", "text", "訓練", eid="e1")])
    orig = app.repo.buffer_message
    monkeypatch.setattr(app.repo, "buffer_message", lambda *a: (_ for _ in ()).throw(RuntimeError("ddb")))
    with pytest.raises(RuntimeError):
        handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    monkeypatch.setattr(app.repo, "buffer_message", orig)
    handlers.receiver_handler(url_event(body, sig=sign(body)), None)
    assert len(app.repo.list_pending("U_OWNER")) == 1


def test_receiver_non_text_reply_failure_is_swallowed(app):
    def boom(token, text):
        raise RuntimeError("line down")
    app.line.reply = boom
    body = payload([msg_event("U_OWNER", "sticker", None, eid="e3")])
    assert handlers.receiver_handler(url_event(body, sig=sign(body)), None)["statusCode"] == 200


def test_worker_calendar_not_shared_pushes_notice(app):
    from shobodan_bot.gcal_client import CalendarAccessDenied
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.process_raises = CalendarAccessDenied()
    handlers.worker_handler({}, None)
    assert "カレンダーにアクセスできません" in app.line.pushes[-1][1]


def test_worker_waits_for_lock_then_processes(app, monkeypatch):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    assert app.repo.acquire_lock("U_OWNER", datetime.now(JST), ttl_seconds=300)
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 2:  # 待機1回目で、先に動いていた処理がロックを返す
            app.repo.release_lock("U_OWNER")
    monkeypatch.setattr(handlers.time, "sleep", fake_sleep)
    handlers.worker_handler({}, None)
    assert [t for _, t in app.processed[0]] == ["訓練"]
    assert app.repo.acquire_lock("U_OWNER", datetime.now(JST), ttl_seconds=300)  # 終わったらロックを返している


def test_worker_gives_up_waiting_near_timeout(app, monkeypatch):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok")
    app.repo.acquire_lock("U_OWNER", datetime.now(JST), ttl_seconds=300)

    class Ctx:
        def get_remaining_time_in_millis(self):
            return 30_000
    handlers.worker_handler({}, Ctx())
    assert app.processed == []
    assert len(app.repo.list_pending("U_OWNER")) == 1  # 消さずに残す(ロックを持つ処理が拾う)


def test_worker_drains_messages_that_arrive_while_processing(app):
    app.repo.buffer_message("U_OWNER", NOW, "1通目", "tok1")

    def process(texts, today):
        app.processed.append(texts)
        if len(app.processed) == 1:
            app.repo.buffer_message("U_OWNER", NOW.replace(second=30), "2通目", "tok2")
        return "ok"
    app.process = process
    handlers.worker_handler({}, None)
    assert [[t for _, t in b] for b in app.processed] == [["1通目"], ["2通目"]]


def test_build_deps_does_not_create_ai_client_until_processing(monkeypatch):
    import shobodan_bot.extract as extract_mod
    from shobodan_bot import config
    created = []
    monkeypatch.setattr(extract_mod, "build_client", lambda key: created.append(key) or object())
    monkeypatch.setattr(config, "_cache", Settings(
        line_channel_secret=SECRET, line_access_token="tok", anthropic_api_key="k",
        google_service_account_json="{}", owner_user_id="U_OWNER", calendar_id="c", group_name="g",
        table_name="t", claude_model="m", worker_function_name="worker"))
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
    with mock_aws():
        handlers._build_deps.__wrapped__()
    assert created == []


def test_build_deps_creates_aws_clients_lazily(monkeypatch):
    import boto3 as boto3_mod
    from shobodan_bot import config
    made = []
    monkeypatch.setattr(boto3_mod, "resource", lambda *a, **k: made.append(("resource", a)) or type("R", (), {"Table": lambda self, n: object()})())
    monkeypatch.setattr(boto3_mod, "client", lambda *a, **k: made.append(("client", a)) or object())
    monkeypatch.setattr(config, "_cache", Settings(
        line_channel_secret=SECRET, line_access_token="tok", anthropic_api_key="k",
        google_service_account_json="{}", owner_user_id="U_OWNER", calendar_id="c", group_name="g",
        table_name="t", claude_model="m", worker_function_name="worker"))
    app = handlers._build_deps.__wrapped__()
    assert made == []  # 署名検証だけなら、AWSの部品は作らない
    app.repo
    assert [m[0] for m in made] == ["resource"]
