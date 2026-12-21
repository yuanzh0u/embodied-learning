"""从 md2html 产出的自包含 HTML 里取回原始 Markdown 源码树。

``wiki.py md2html`` 把每页 ``read_page`` 归一后的原始 Markdown（含 frontmatter）
内嵌在 ``<script type="application/json" id="md2html-sources">`` 数据岛里。本模块
把那个岛解出来落回 ``.md`` 文件树：键是相对批次共同基目录的 posix 路径，值是源文
原文。先解析、校验全部键与目标路径，再一次性落盘——失败不写任何文件。绝对路径、
盘符前缀、含 ``..``/反斜杠/空段的键一律拒绝（防路径穿越）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

from embodied_learning.atomicio import atomic_write_text

SOURCES_ISLAND_ID = "md2html-sources"
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")

KNOWN_LIMITATIONS = """\
已知限制：
  * 只认 wiki.py md2html 产出的数据岛（id="md2html-sources"）；别的 HTML 报错退出。
  * 图片/附件等非 md 资产不在数据岛里，不随提取还原。
  * --output 指向源树会覆盖原文件（需 --force），先提取到新目录更安全。"""


class _IslandParser(HTMLParser):
    """收集 ``<script id="md2html-sources">`` 元素的 CDATA 文本（src/type 不匹配）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_island = False
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._in_island:
            return
        if tag != "script":
            return
        for name, value in attrs:
            if name == "id" and value == SOURCES_ISLAND_ID:
                self._in_island = True
                return

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_island:
            self._in_island = False

    def handle_data(self, data: str) -> None:
        if self._in_island:
            self._chunks.append(data)

    @property
    def text(self) -> str:
        return "".join(self._chunks)


def _safe_relative(key: str) -> bool:
    """键必须是安全的相对 posix 路径：非空、无首尾空白、无反斜杠/盘符/绝对前缀。

    按 ``/`` 切段后每段不得为 ``""``/``"."``/``".."``（空段即双斜杠或尾斜杠）。
    """
    if not key or key != key.strip():
        return False
    if "\\" in key or key.startswith("/") or _DRIVE_PREFIX.match(key):
        return False
    segments = key.split("/")
    return all(segment not in ("", ".", "..") for segment in segments)


def extract_sources(html_text: str) -> dict[str, str]:
    """解析数据岛成 ``{posix 相对路径: 原始 md}``。

    岛缺失/JSON 非法/非字符串键值/键不安全 → ``ValueError``；
    岛存在但为空对象 → 返回 ``{}``（调用方决定是否报错）。
    """
    parser = _IslandParser()
    parser.feed(html_text)
    parser.close()
    raw = parser.text.strip()
    if not raw:
        raise ValueError(f"no sources island (id={SOURCES_ISLAND_ID}) in document")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"sources island is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("sources island is not a JSON object")
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("sources island keys and values must be strings")
        if not _safe_relative(key):
            raise ValueError(f"unsafe source key: {key!r}")
    return data


def run(args: argparse.Namespace) -> int:
    """读 HTML → 解析数据岛 → 校验全部目标 → 原子落盘（失败零写入）。"""
    html_path = Path(args.html)
    try:
        text = html_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"md2extract: {exc}", file=sys.stderr)
        return 1
    try:
        sources = extract_sources(text)
    except ValueError as exc:
        print(f"md2extract: {exc}", file=sys.stderr)
        return 1
    if not sources:
        print(f"md2extract: no embedded markdown sources in {html_path}", file=sys.stderr)
        return 1

    out = Path(args.output) if args.output else html_path.resolve().parent / "md2extract"
    out_resolved = out.resolve()
    targets: list[tuple[Path, str]] = []
    for key, value in sources.items():
        target = out / key
        if not target.resolve().is_relative_to(out_resolved):
            print(f"md2extract: refusing path outside output dir: {key!r}", file=sys.stderr)
            return 1
        targets.append((target, value))

    if not args.force:
        existing = [target for target, _ in targets if target.exists()]
        if existing:
            preview = ", ".join(str(item) for item in existing[:3])
            print(
                f"md2extract: {len(existing)} file(s) already exist; pass --force "
                f"to overwrite ({preview})",
                file=sys.stderr,
            )
            return 1

    try:
        for target, value in targets:
            atomic_write_text(target, value)
    except OSError as exc:
        print(f"md2extract: {exc}", file=sys.stderr)
        return 1
    print(f"extracted {len(targets)} markdown file(s) into {out}")
    return 0
