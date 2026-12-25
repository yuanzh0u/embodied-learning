"""Venue catalog for conference-list harvesting.

Maps a short conference id to the harvest channels that can serve it:

- ``papercopilot_conf``: the slug papercopilot's admin-ajax list takes as
  ``conf`` (all venues below are present there; papercopilot has more).
- ``openreview_invitation``: OpenReview submission-invitation template, or
  ``None`` when the venue is not on the public OpenReview API — CVPR / ICCV /
  ECCV live under the ``thecvf.com`` domain (e.g.
  ``thecvf.com/CVPR/2027/Conference``), 3DV under ``3DV``; ICRA / IROS use
  PaperPlaza and only appear on OpenReview as DBLP records.

Whether a year's notes are searchable is upstream state, not defined here:
the venue group must exist and its submissions must be public (e.g. 2026-12:
ICLR 2027, CVPR 2026 and 3DV 2025 return notes; a brand-new venue such as
CVPR 2027 may exist with 0 public notes until submissions open). papercopilot
year availability: ICLR 2027, CVPR 2026, ICCV 2025, ECCV 2024/2026, 3DV 2025,
IROS 2024, ICRA 2024.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Conference:
    id: str
    label: str
    papercopilot_conf: str | None
    openreview_invitation: str | None  # "{year}" placeholder
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "papercopilot_conf": self.papercopilot_conf,
            "openreview_invitation": self.openreview_invitation,
            "notes": self.notes,
        }


CONFERENCES: dict[str, Conference] = {
    "iclr": Conference(
        "iclr", "ICLR", "iclr", "ICLR.cc/{year}/Conference/-/Submission",
        "OpenReview 投稿与评审可读；录用/拒稿标签走 papercopilot。",
    ),
    "cvpr": Conference(
        "cvpr", "CVPR", "cvpr", "thecvf.com/CVPR/{year}/Conference/-/Submission",
        "OpenReview（thecvf.com 域）：投稿可读；录用/评审走 papercopilot。",
    ),
    "iccv": Conference(
        "iccv", "ICCV", "iccv", "thecvf.com/ICCV/{year}/Conference/-/Submission",
        "OpenReview（thecvf.com 域）：投稿可读；录用/评审走 papercopilot。",
    ),
    "eccv": Conference(
        "eccv", "ECCV", "eccv", "thecvf.com/ECCV/{year}/Conference/-/Submission",
        "OpenReview（thecvf.com 域）：投稿可读；录用/评审走 papercopilot。",
    ),
    "3dv": Conference(
        "3dv", "3DV", "3dv", "3DV/{year}/Conference/-/Submission",
        "OpenReview 投稿可读；invitation 不带 .cc（3DV/2025/...）。",
    ),
    "siggraph": Conference(
        "siggraph", "SIGGRAPH", "siggraph", None,
        "ACM TOG 期刊轨；papercopilot 有录用列表（无摘要），摘要按 DOI/标题从 OpenAlex 的 TOG works 补。",
    ),
    "siggraph-asia": Conference(
        "siggraph-asia", "SIGGRAPH Asia", "siggraphasia", None,
        "papercopilot 的 conf slug 是 siggraphasia（页面路径仍是 siggraph-asia）；摘要同样从 OpenAlex TOG 补。",
    ),
    "iros": Conference(
        "iros", "IROS", "iros", None,
        "PaperPlaza；papercopilot 行的 forum 值是 IEEE Xplore 文档号。",
    ),
    "icra": Conference(
        "icra", "ICRA", "icra", None,
        "PaperPlaza；papercopilot 行的 forum 值是 IEEE Xplore 文档号。",
    ),
}


def get_conference(ident: str) -> Conference | None:
    return CONFERENCES.get(str(ident).strip().lower())


def list_conferences() -> list[Conference]:
    return list(CONFERENCES.values())


def invitation_for(ident: str, year: int | str) -> str:
    """Resolve ``--conference`` + ``--year`` to an OpenReview invitation id."""
    conf = get_conference(ident)
    if conf is None:
        known = ", ".join(CONFERENCES)
        raise ValueError(f"unknown conference {ident!r} (known: {known})")
    if not conf.openreview_invitation:
        raise ValueError(
            f"{conf.id}: no public OpenReview submission venue ({conf.notes}); "
            "use harvest-papercopilot for this conference"
        )
    return conf.openreview_invitation.format(year=str(year).strip())


def run(args: Any) -> int:
    """`list-conferences`: print the venue catalog (text or JSON)."""
    rows = [conf.to_dict() for conf in list_conferences()]
    if getattr(args, "format", "text") == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        invitation = row["openreview_invitation"] or "-"
        print(f"{row['id']}\t{row['papercopilot_conf']}\t{invitation}\t{row['label']}")
    return 0
