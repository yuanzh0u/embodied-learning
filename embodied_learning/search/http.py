"""Shared HTTP retry policy for the search layer.

One implementation of the transient-error retry helpers that used to be
copy-pasted across arxiv.py / semantic_scholar.py / citation_expansion.py /
influence.py / problem_relevance.py ("copied from search_arxiv.py").
Request pacing still goes through ``embodied_learning.ratelimit.gated_urlopen``;
this module only decides whether and how long to wait between attempts.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from embodied_learning import ratelimit
from embodied_learning.config import MAX_RETRIES, TRANSIENT_HTTP_CODES



def bounded_retries(value: int) -> int:
    return max(0, min(value, MAX_RETRIES))


def retry_after_seconds(exc: Exception) -> float | None:
    if not isinstance(exc, urllib.error.HTTPError):
        return None
    retry_after = exc.headers.get("Retry-After") if exc.headers else None
    if not retry_after:
        return None
    try:
        parsed = float(retry_after)
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in TRANSIENT_HTTP_CODES
    return isinstance(exc, (TimeoutError, urllib.error.URLError, OSError))


def retry_wait_seconds(exc: Exception, attempt: int, retry_base_seconds: float, retry_max_seconds: float) -> float:
    retry_after = retry_after_seconds(exc)
    if retry_after is not None:
        return max(0.0, min(retry_after, retry_max_seconds))
    return max(0.0, min(retry_base_seconds * (2**attempt), retry_max_seconds))


def fetch_gated_json(
    request: urllib.request.Request,
    *,
    group: str,
    timeout: float,
    retries: int,
    wait: Callable[[Exception, int], float],
    retry_http_codes: frozenset[int] = TRANSIENT_HTTP_CODES,
) -> Any | None:
    """GET one JSON payload through the machine-wide gate, with a retry loop.

    ``wait(exc, attempt)`` returns the seconds to sleep after a retryable
    failure: HTTP errors in ``retry_http_codes`` and transport errors. Any
    other HTTP error raises immediately; ``None`` is returned when retries are
    exhausted.
    """
    for attempt in range(max(1, retries)):
        try:
            with ratelimit.gated_urlopen(request, group=group, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code not in retry_http_codes:
                raise
            time.sleep(wait(exc, attempt))
        except Exception as exc:  # noqa: BLE001 - transient transport failure
            time.sleep(wait(exc, attempt))
    return None
