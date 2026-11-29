"""取得とキャッシュ。bosai JSON は非公式・仕様書なしなので、失敗は例外で上に返す。"""
from __future__ import annotations

import time
from typing import Any

import httpx

USER_AGENT = "jma-bosai-mcp/0.1 (personal use)"
TIMEOUT = 10.0

_cache: dict[str, tuple[float, Any]] = {}


class FetchError(Exception):
    """取得・パースに失敗した。推測値は返さず、この例外で「取得できない」と伝える。"""


def _get(url: str) -> httpx.Response:
    try:
        r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        r.raise_for_status()
        return r
    except httpx.HTTPError as e:
        raise FetchError(f"{url} の取得に失敗: {e}") from e


def fetch_json(url: str, ttl: float = 120) -> Any:
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    try:
        data = _get(url).json()
    except ValueError as e:
        raise FetchError(f"{url} が JSON として読めない: {e}") from e
    _cache[url] = (time.monotonic(), data)
    return data


def fetch_bytes(url: str, ttl: float = 300) -> bytes:
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    data = _get(url).content
    _cache[url] = (time.monotonic(), data)
    return data
