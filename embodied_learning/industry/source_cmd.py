"""`sources` subcommand: list the 18 source families or probe reachability."""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

from embodied_learning import ratelimit
from embodied_learning.industry.sources import SOURCE_SPECS


def _probe(url: str, timeout: float = 8.0) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "embodied-learning-industry-intel/0.1"})
    try:
        with ratelimit.gated_urlopen(request, group="industry_site", timeout=timeout) as response:
            return f"http_{response.status}"
    except urllib.error.HTTPError as exc:
        return f"http_{exc.code}"
    except Exception as exc:  # noqa: BLE001
        return f"error:{type(exc).__name__}"


def run(args: argparse.Namespace) -> int:
    rows = []
    for family, spec in SOURCE_SPECS.items():
        row = spec.to_dict()
        if getattr(args, "probe", False):
            url = spec.base_urls[0] if spec.base_urls else ""
            row["probe"] = _probe(url) if url else "no_base_url"
        rows.append(row)
    if getattr(args, "list_only", False) or not getattr(args, "probe", False):
        print("\n".join(f"{row['family']}\t{row['tier']}\t{row['label']}" for row in rows))
        return 0
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0
