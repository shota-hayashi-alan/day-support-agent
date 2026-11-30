"""設定値。秘密情報はSSMパラメータストア(SecureString)、それ以外は環境変数から読む。"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MODEL = "claude-sonnet-5-5"

_SECRETS = {
    "line_channel_secret": "line/channel_secret",
    "line_access_token": "line/access_token",
    "anthropic_api_key": "anthropic/api_key",
    "google_client_id": "google/client_id",
    "google_client_secret": "google/client_secret",
    "google_refresh_token": "google/refresh_token",
}


@dataclass(frozen=True)
class Settings:
    line_channel_secret: str
    line_access_token: str
    anthropic_api_key: str
    google_client_id: str
    google_client_secret: str
    google_refresh_token: str
    owner_user_id: str
    calendar_id: str
    group_name: str
    table_name: str
    claude_model: str
    worker_function_name: str


_cache: Settings | None = None


def load_settings(ssm=None) -> Settings:
    """SSMと環境変数から設定を読み込む。Lambdaのコンテナ内ではキャッシュする。"""
    global _cache
    if _cache is not None:
        return _cache
    if ssm is None:
        import boto3
        ssm = boto3.client("ssm")
    prefix = os.environ.get("SSM_PREFIX", "/shobodan-bot/")
    secrets = {}
    for field, name in _SECRETS.items():
        resp = ssm.get_parameter(Name=prefix + name, WithDecryption=True)
        secrets[field] = resp["Parameter"]["Value"]
    _cache = Settings(
        **secrets,
        owner_user_id=os.environ["OWNER_LINE_USER_ID"],
        calendar_id=os.environ.get("CALENDAR_ID", "primary"),
        group_name=os.environ.get("LINE_GROUP_NAME", "消防団"),
        table_name=os.environ["TABLE_NAME"],
        claude_model=os.environ.get("CLAUDE_MODEL") or DEFAULT_MODEL,
        worker_function_name=os.environ.get("WORKER_FUNCTION_NAME", ""),
    )
    return _cache
