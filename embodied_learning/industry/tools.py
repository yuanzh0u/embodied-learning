"""Dedicated search / fetch tool channel (DMXAPI DeepSeek tools).

The host sandbox cannot reach several public sites directly. The model gateway
exposes two HTTP tools that do: POST /v1/tools/search (fast, up to 50 results,
optional page content) and POST /v1/tools/fetch (page → Markdown). The key is
read from DMXAPI_API_KEY or the gateway token in ANTHROPIC_AUTH_TOKEN.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from embodied_learning.config import (
    INDUSTRY_TOOL_API_KEY_ENVS,
    INDUSTRY_TOOL_BASE_URL,
    INDUSTRY_TOOL_FETCH_TIMEOUT_S,
    INDUSTRY_TOOL_SEARCH_TIMEOUT_S,
)
from embodied_learning import ratelimit

_GROUP = "dmxapi"


def _api_key() -> str:
    for name in INDUSTRY_TOOL_API_KEY_ENVS:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def available() -> bool:
    return bool(_api_key())


def _post(path: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    key = _api_key()
    if not key:
        raise RuntimeError("tool channel key missing (DMXAPI_API_KEY / ANTHROPIC_AUTH_TOKEN)")
    url = INDUSTRY_TOOL_BASE_URL.rstrip("/") + path
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with ratelimit.gated_urlopen(request, group=_GROUP, timeout=timeout_s) as response:
        raw = response.read()
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"tool channel {path}: non-object response")
    if payload.get("error"):
        err = payload["error"]
        message = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"tool channel {path}: {message}")
    return payload


def search(query: str, count: int = 10, *, need_content: bool = False) -> list[dict[str, Any]]:
    """Search the web; returns [{title, url, snippet, summary, content, date}]."""

    body = {
        "query": str(query)[:128],
        "count": max(1, min(int(count), 50)),
        "need_content": bool(need_content),
    }
    payload = _post("/search", body, INDUSTRY_TOOL_SEARCH_TIMEOUT_S)
    results = payload.get("results")
    if not isinstance(results, list):
        return []
    out: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").split("#", 1)[0]
        title = str(item.get("title") or "").strip()
        if not url or not title:
            continue
        out.append({
            "title": title,
            "url": url,
            "snippet": str(item.get("snippet") or ""),
            "summary": str(item.get("summary") or ""),
            "content": str(item.get("content") or ""),
            "date": str(item.get("date") or "")[:10],
            "site_name": str(item.get("site_name") or ""),
            "authority": item.get("authority"),
        })
    return out


def fetch(url: str) -> dict[str, str]:
    """Fetch a page as Markdown via the gateway; returns {title, content}."""

    payload = _post("/fetch", {"url": str(url)}, INDUSTRY_TOOL_FETCH_TIMEOUT_S)
    return {
        "title": str(payload.get("title") or ""),
        "content": str(payload.get("content") or ""),
    }
