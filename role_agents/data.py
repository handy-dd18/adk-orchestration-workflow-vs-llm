"""Reads the mock data. Each bucket is readable by one role only."""

from __future__ import annotations

import asyncio
import functools
import json
import os
import re

from .record import current

API_SECONDS = 0.5  # the same usual response time as the Cloud Run mock APIs
SLOW_SECONDS = {"F3": 3, "F4": 30}


class Unavailable(Exception):
    """The data store answered with a server error."""


@functools.cache
def _bucket(name: str):
    from google.cloud import storage

    return storage.Client().bucket(name)


def _load(kind: str, key: str) -> object | None:
    """The object `<key>.json` of a bucket, or of a local folder in tests. None if missing."""
    if folder := os.environ.get("DATA_DIR"):
        path = os.path.join(folder, kind, f"{key}.json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    from google.api_core.exceptions import NotFound

    try:
        text = _bucket(os.environ["DATA_BUCKET"]).blob(f"{key}.json").download_as_text(retry=None)
    except NotFound:
        return None
    return json.loads(text)


async def _read(kind: str, key: str) -> dict:
    await asyncio.sleep(API_SECONDS)
    if not re.fullmatch(r"[A-Za-z0-9-]+", key):
        return {"error": "not_found"}
    found = await asyncio.to_thread(_load, kind, key)
    result = {"error": "not_found"} if found is None else found
    current()["source"] = result
    return result


async def read_order(order_id: str) -> dict:
    """注文番号から注文情報を読む。

    Args:
        order_id: 注文番号
    """
    record = current()
    fault = record["fault"]
    if fault == "F2" or fault == "F1" and record["attempt"] == 1:
        raise Unavailable("order store: 503")
    if fault in SLOW_SECONDS:
        await asyncio.sleep(SLOW_SECONDS[fault])
    return await _read("orders", order_id)


async def read_policy(category: str) -> dict:
    """分類に対応する規約を読む。

    Args:
        category: 分類の名前
    """
    if current()["fault"] == "F5":
        raise Unavailable("policy store: 503")
    return await _read("policies", category)
