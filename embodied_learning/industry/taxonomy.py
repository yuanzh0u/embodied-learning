"""Domain taxonomy: industry-chain segments, fact types, normalization helpers.

These are structural lookup tables interpreted by the industry modules, so
they live here rather than in config.py (see ADR 0005).
"""

from __future__ import annotations

import re
import unicodedata
import urllib.parse

# id -> (Chinese label, keywords for rule-based classification)
CHAIN_SEGMENTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "core_components": ("核心零部件", ("component", "零部件", "零部件", "零部件供应", "parts")),
    "actuators_reducers": ("关节/执行器/减速器", ("actuator", "reducer", "joint", "伺服", "谐波", "减速器", "执行器", "电机", "motor", "gear")),
    "sensors_perception": ("传感器与感知", ("sensor", "lidar", "camera", "tactile", "force torque", "传感器", "感知", "触觉", "六维力")),
    "dexterous_hands": ("灵巧手/末端执行器", ("dexterous hand", "gripper", "end effector", "灵巧手", "夹爪", "末端")),
    "power_battery": ("电源与电池", ("battery", "power", "电池", "电源", "续航")),
    "chips_compute": ("芯片与算力", ("chip", "soc", "compute", "processor", "芯片", "算力", "主控")),
    "humanoid_bodies": ("人形/双足本体", ("humanoid", "biped", "双足", "人形", "机器人本体")),
    "mobile_bases": ("四足/轮式/移动底盘", ("quadruped", "wheeled", "mobile robot", "amr", "agv", "四足", "轮式", "底盘", "机器狗")),
    "arms_manipulators": ("机械臂与操作", ("manipulator", "arm", "cobot", "机械臂", "协作机器人", "操作")),
    "brain_models": ("大脑/VLA/世界模型", ("vla", "foundation model", "world model", "embodied model", "大模型", "世界模型", "具身模型", "大脑")),
    "control_software": ("运动控制/遥操作/仿真数据", ("teleoperation", "simulation", "sim2real", "data collection", "control", "遥操作", "仿真", "数据采集", "运动控制")),
    "system_integration": ("系统集成与部署服务", ("integration", "deployment", "solution", "集成", "部署", "解决方案")),
    "applications": ("下游应用", ("logistics", "warehouse", "service", "home", "healthcare", "agriculture", "inspection", "物流", "仓储", "服务", "家庭", "医疗", "农业", "巡检", "工业", "零售")),
}

SEGMENT_LABELS: dict[str, str] = {key: value[0] for key, value in CHAIN_SEGMENTS.items()}

# Fact types collected for the demo. `numeric` membership for the tier gate is
# configured separately (config.INDUSTRY_NUMERIC_FACT_TYPES).
FACT_TYPES: dict[str, str] = {
    "company_profile": "公司概况",
    "funding_round": "融资轮次",
    "valuation": "估值",
    "total_funding": "累计融资",
    "revenue": "收入",
    "sales_orders": "销量/订单",
    "customers_deployments": "客户与部署",
    "products": "产品发布与规格",
    "employees": "员工规模",
    "leadership": "核心团队/人事",
    "partnerships": "合作与生态",
    "facilities_capacity": "产能与设施",
    "patents_count": "专利数量",
    "hiring": "招聘信号",
    "public_market": "上市/证券",
    "policy": "政策与监管",
    "awards": "奖项与榜单",
    "equity_chain": "股权结构",
    "other": "其他",
}

FUNDING_ROUND_ALIASES: dict[str, str] = {
    "pre-seed": "pre_seed", "preseed": "pre_seed", "种子轮": "seed", "种子": "seed",
    "seed": "seed", "angel": "angel", "天使轮": "angel", "天使": "angel",
    "pre-a": "pre_a", "prea": "pre_a", "pre-a轮": "pre_a",
    "series a": "series_a", "a轮": "series_a", "a+轮": "series_a_plus",
    "series b": "series_b", "b轮": "series_b", "b+轮": "series_b_plus",
    "series c": "series_c", "c轮": "series_c", "series d": "series_d", "d轮": "series_d",
    "series e": "series_e", "e轮": "series_e", "ipo": "ipo", "上市": "ipo",
    "strategic": "strategic", "战略融资": "strategic", "战略投资": "strategic",
    "growth": "growth", "debt": "debt", "grant": "grant", "收购": "acquisition",
}

DEFAULT_INDUSTRY_TERMS: tuple[str, ...] = (
    "humanoid robot",
    "embodied AI",
    "robot foundation model",
    "dexterous hand",
    "VLA robot",
    "quadruped robot",
    "robot manipulation",
    "具身智能",
    "人形机器人",
)

# Equirectangular map anchor points for the offline country bubble chart.
COUNTRY_CENTROIDS: dict[str, tuple[float, float]] = {
    "China": (104.2, 35.9), "United States": (-98.5, 39.8), "USA": (-98.5, 39.8),
    "Japan": (138.3, 36.2), "South Korea": (127.8, 35.9), "Germany": (10.5, 51.2),
    "United Kingdom": (-3.4, 55.4), "France": (2.2, 46.2), "Canada": (-106.3, 56.1),
    "Switzerland": (8.2, 46.8), "Sweden": (18.6, 60.1), "Norway": (8.5, 60.5),
    "Finland": (25.7, 61.9), "Netherlands": (5.3, 52.1), "Italy": (12.6, 41.9),
    "Spain": (-3.7, 40.4), "Israel": (34.9, 31.0), "Singapore": (103.8, 1.35),
    "India": (78.9, 20.6), "Australia": (133.8, -25.3), "Brazil": (-51.9, -14.2),
    "Mexico": (-102.6, 23.6), "Chile": (-71.5, -35.7), "Argentina": (-63.6, -38.4),
    "Poland": (19.1, 52.1), "Austria": (14.6, 47.5), "Belgium": (4.5, 50.5),
    "Denmark": (9.5, 56.3), "Ireland": (-8.2, 53.4), "Portugal": (-8.2, 39.4),
    "Czech Republic": (15.5, 49.8), "Ukraine": (31.2, 48.4), "Russia": (90.0, 66.0),
    "Turkey": (35.2, 39.0), "Saudi Arabia": (45.1, 23.9), "UAE": (54.4, 23.4),
    "United Arab Emirates": (54.4, 23.4), "Egypt": (30.8, 26.8), "South Africa": (25.1, -30.6),
    "Thailand": (100.9, 15.9), "Vietnam": (108.3, 14.1), "Indonesia": (113.9, -0.8),
    "Malaysia": (101.9, 4.2), "Philippines": (121.8, 12.9), "Taiwan": (120.9, 23.7),
    "New Zealand": (172.8, -41.3),
}


def normalize_whitespace(value: object) -> str:
    return " ".join(str(value or "").split())


def normalize_company_name(value: object) -> str:
    """NFKC + casefold + strip legal suffixes and punctuation for matching."""

    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
    text = re.sub(r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|llc|plc|gmbh|sa|sas|bv|ag|pte|kk)\b", " ", text)
    return " ".join(text.split())


def normalize_domain(value: object) -> str:
    """Website URL → bare lowercase host (no scheme, no www, no path)."""

    raw = str(value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = urllib.parse.urlsplit(raw).netloc.lower()
    except ValueError:
        return ""
    host = host.rsplit("@", 1)[-1].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host.strip(".")


def normalize_funding_round(value: object) -> str:
    key = normalize_whitespace(value).casefold()
    if not key:
        return "unknown"
    return FUNDING_ROUND_ALIASES.get(key, re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", key).strip("_"))


def classify_segments(text: object) -> list[str]:
    """Rule-based chain-segment classification; returns taxonomy ids in order."""

    haystack = str(text or "").casefold()
    hits: list[str] = []
    for segment, (_, keywords) in CHAIN_SEGMENTS.items():
        if any(k.casefold() in haystack for k in keywords):
            hits.append(segment)
    return hits


def country_centroid(country: object) -> tuple[float, float] | None:
    key = normalize_whitespace(country)
    if key in COUNTRY_CENTROIDS:
        return COUNTRY_CENTROIDS[key]
    lowered = key.casefold()
    for name, point in COUNTRY_CENTROIDS.items():
        if name.casefold() == lowered:
            return point
    return None
