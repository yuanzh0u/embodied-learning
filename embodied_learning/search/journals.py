"""Journal catalog for the OpenAlex journal-article harvester.

Each entry names a journal and its OpenAlex source id; ``search.py
list-journals`` prints the catalog and ``search.py harvest-openalex --journal
<id>`` walks that source's works for a date range. The requested four are
TPAMI / IJCV / ACM TOG / IEEE RA-L; the rest are related vision, robotics,
graphics and remote-sensing journals.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Journal:
    id: str
    label: str
    issn: str
    openalex_source_id: str
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "issn": self.issn,
            "openalex_source_id": self.openalex_source_id,
            "notes": self.notes,
        }


JOURNALS: dict[str, Journal] = {
    "tpami": Journal(
        "tpami", "IEEE TPAMI", "0162-8828", "S199944782",
        "模式识别与机器学习旗舰刊；用户指定。",
    ),
    "ijcv": Journal(
        "ijcv", "International Journal of Computer Vision (IJCV)", "0920-5691", "S25538012",
        "计算机视觉老牌期刊；用户指定。",
    ),
    "tog": Journal(
        "tog", "ACM Transactions on Graphics (TOG)", "0730-0301", "S185367456",
        "SIGGRAPH / SIGGRAPH Asia 的期刊轨载体；用户指定。",
    ),
    "ral": Journal(
        "ral", "IEEE Robotics and Automation Letters (RA-L)", "2377-3766", "S4210169774",
        "机器人快报期刊；用户指定。",
    ),
    "tro": Journal(
        "tro", "IEEE Transactions on Robotics (T-RO)", "1552-3098", "S144620930",
        "机器人旗舰期刊。",
    ),
    "ijrr": Journal(
        "ijrr", "The International Journal of Robotics Research (IJRR)", "0278-3649", "S73484101",
        "机器人经典期刊（Sage）。",
    ),
    "tip": Journal(
        "tip", "IEEE Transactions on Image Processing (TIP)", "1057-7149", "S4210173141",
        "图像处理旗舰期刊。",
    ),
    "tits": Journal(
        "tits", "IEEE Transactions on Intelligent Transportation Systems (T-ITS)", "1524-9050", "S144771191",
        "自动驾驶 / 交通感知相关。",
    ),
    "pattern-recognition": Journal(
        "pattern-recognition", "Pattern Recognition", "0031-3203", "S414566",
        "模式识别期刊（Elsevier）。",
    ),
    "autonomous-robots": Journal(
        "autonomous-robots", "Autonomous Robots", "0929-5593", "S144091109",
        "自主机器人期刊（Springer）。",
    ),
    "isprs-jprs": Journal(
        "isprs-jprs", "ISPRS Journal of Photogrammetry and Remote Sensing", "0924-2716", "S173339282",
        "摄影测量 / 点云 / 三维重建相关。",
    ),
    "t-ase": Journal(
        "t-ase", "IEEE Transactions on Automation Science and Engineering (T-ASE)", "1545-5955", "S34881539",
        "自动化科学与工程（Springer, 机器人应用）。",
    ),
}


def get_journal(ident: str) -> Journal | None:
    return JOURNALS.get(str(ident).strip().lower())


def list_journals() -> list[Journal]:
    return list(JOURNALS.values())


def run(args: Any) -> int:
    """`list-journals`: print the journal catalog (text or JSON)."""
    rows = [journal.to_dict() for journal in list_journals()]
    if getattr(args, "format", "text") == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        print(f"{row['id']}\t{row['openalex_source_id']}\t{row['issn']}\t{row['label']}")
    return 0
