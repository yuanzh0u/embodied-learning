"""把 Markdown 转成自包含 HTML：单文件直出，多文件/目录合成可翻页的单 HTML 包。

渲染复用 wiki 的 Markdown 子集（``render_markdown``），CSS/JS 全内联、零外部
依赖；视觉风格与 Wiki「导出 HTML」按钮（export-sheet）保持一致。输入支持单个
md、多个 md、目录扫描（``--recursive`` 递归，``.`` 开头项始终跳过）。多页时产出
单文件 bundle：目录抽屉默认隐藏、不占正文版面，抽屉内同一组件里放多 md 页切换
与当前 md 的章节大纲；批内 ``.md`` 互链自动改写成页内锚点。
"""

from __future__ import annotations

import argparse
import html
import os
import re
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from embodied_learning.atomicio import atomic_write_text
from embodied_learning.utils.frontmatter import parse_frontmatter
from embodied_learning.wiki.publish.markdown import (
    MarkdownResult,
    first_heading,
    markdown_to_plain,
    render_markdown,
)

MARKDOWN_SUFFIXES = {".md", ".markdown"}
SAFE_SCHEMES = {"http", "https", "mailto"}
_SAFE_IMAGE_SCHEMES = {"http", "https"}
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_ID_ATTR = re.compile(r'\bid="([^"]+)"')

KNOWN_LIMITATIONS = """\
已知限制：
  * 页锚点随标题变化（slug 源自标题文本，标题改了锚点就变）。
  * 跨页链接改写成页锚点时丢弃 #fragment（页内锚点直达暂不支持）。
  * 跨页同名标题的 heading id 会重复，锚点解析当前页优先。
  * 渲染语义是 wiki 的 Markdown 子集（嵌套列表拍平为一层）。
  * 超大集合产出单个大 HTML，属预期行为。"""


@dataclass(frozen=True)
class Page:
    """一页成品：来源路径、页标题、页 slug（bundle 里的 article id）、HTML、章节表。

    ``toc`` 为 ``(level, anchor, label)`` 三元组（level ≤ 3），供目录抽屉的
    章节大纲使用。
    """

    path: Path
    title: str
    slug: str
    html: str
    toc: tuple[tuple[int, str, str], ...] = ()


# ── 输入收集 ──────────────────────────────────────────────


def _scan_directory(root: Path, recursive: bool) -> list[Path]:
    """目录内按文件名排序收集 Markdown；跳过 ``.`` 开头项（含子目录）。"""
    found: list[Path] = []

    def walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda item: item.name):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                if recursive:
                    walk(entry)
            elif entry.is_file() and entry.suffix.lower() in MARKDOWN_SUFFIXES:
                found.append(entry)

    walk(root)
    return found


def collect_inputs(
    inputs: Sequence[Path],
    *,
    recursive: bool = False,
    output: Path | None = None,
) -> list[Path]:
    """把混合输入展开成去重保序的 Markdown 文件清单。

    - 显式文件必须存在且扩展名是 ``.md``/``.markdown``（坏输入整体失败，不静默跳过）。
    - 目录只收白名单扩展名文件，目录内按文件名排序，``.`` 开头项始终跳过；
      空目录（收不到任何 md）报错。
    - 同一文件重复出现只保留首次；与 ``output`` 同路径的输入跳过（防输出自吞）。
    """
    resolved_output = output.resolve() if output is not None else None
    collected: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        key = path.resolve()
        if resolved_output is not None and key == resolved_output:
            return
        if key in seen:
            return
        seen.add(key)
        collected.append(path)

    for raw in inputs:
        path = Path(raw)
        if path.is_file():
            if path.suffix.lower() not in MARKDOWN_SUFFIXES:
                raise ValueError(f"not a markdown file: {path}")
            add(path)
        elif path.is_dir():
            found = _scan_directory(path, recursive)
            if not found:
                raise ValueError(f"no markdown files in directory: {path}")
            for file_path in found:
                add(file_path)
        elif path.exists():
            raise ValueError(f"not a regular file or directory: {path}")
        else:
            raise ValueError(f"input not found: {path}")
    if not collected:
        raise ValueError("no markdown files to convert (all inputs filtered out)")
    return collected


def read_page(path: Path) -> str:
    """读一页 Markdown：剥 BOM、CRLF 归一为 ``\\n``；解码失败向上抛。"""
    text = path.read_text(encoding="utf-8-sig")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def page_title(path: Path, text: str) -> str:
    """页标题三级：frontmatter ``title`` → 首个标题 → 文件名 stem。"""
    value = parse_frontmatter(text).get("title")
    if isinstance(value, str) and value.strip():
        return value.strip()
    heading = first_heading(text)
    if heading:
        return heading
    return path.stem


def page_slug(title: str, used: set[str]) -> str:
    """页 slug —— 与 markdown 渲染器的 heading slug 同算法（契约测试钉住）。

    小写化 + 非词字符（保留 CJK）压成 ``-``，空 slug 回退 ``section``；
    撞名追加 ``-2``、``-3``…；返回前登记进 ``used``。
    """
    plain = markdown_to_plain(title).lower()
    base = re.sub(r"[^\w一-鿿]+", "-", plain).strip("-") or "section"
    slug = base
    number = 2
    while slug in used:
        slug = f"{base}-{number}"
        number += 1
    used.add(slug)
    return slug


# ── 链接/图片 renderer（render_markdown 的 seam）────────────


def _local_ref(label: str, target: str) -> str:
    return (
        f'<span class="local-ref" title="本地来源：{html.escape(target, quote=True)}">'
        f"{html.escape(label)}</span>"
    )


def _image_ref(alt: str) -> str:
    return f'<span class="local-ref">〔图片：{html.escape(alt or "本地素材")}〕</span>'


def _scheme_of(target: str) -> str | None:
    match = _SCHEME.match(target)
    return match.group(0)[:-1].lower() if match else None


def _is_absolute_local(target: str) -> bool:
    return target.startswith(("/", "~")) or os.path.isabs(target)


def _make_link_renderer(
    *,
    batch: dict[Path, str],
    source_dir: Path,
    single: bool,
) -> Callable[[str, str], str]:
    """链接 seam：外链新窗；危险 scheme 绝不落 href（安全红线）。

    批内 ``.md`` 改写成 ``#{page_slug}``（fragment 丢弃）；批外 ``.md`` 落
    local-ref（不伪造死链）；单文件模式 ``.md`` 改写成 ``.html``（不校验存在）；
    其余相对目标（pdf/html 等）保留原相对 href。
    """

    def render(label: str, target: str) -> str:
        scheme = _scheme_of(target)
        if scheme is not None:
            if scheme in SAFE_SCHEMES:
                return (
                    f'<a href="{html.escape(target, quote=True)}" target="_blank" '
                    f'rel="noopener noreferrer">{html.escape(label)}</a>'
                )
            return _local_ref(label, target)
        if target.startswith("#"):
            return f'<a href="{html.escape(target, quote=True)}">{html.escape(label)}</a>'
        if _is_absolute_local(target):
            return _local_ref(label, target)
        path_part, _, fragment = target.partition("#")
        if path_part.lower().endswith((".md", ".markdown")):
            if single:
                rewritten = re.sub(
                    r"\.(?:md|markdown)$", ".html", path_part, flags=re.IGNORECASE
                )
                href = f"{rewritten}#{fragment}" if fragment else rewritten
                return f'<a href="{html.escape(href, quote=True)}">{html.escape(label)}</a>'
            slug = batch.get((source_dir / path_part).resolve())
            if slug is not None:
                return f'<a href="#{html.escape(slug, quote=True)}">{html.escape(label)}</a>'
            return _local_ref(label, target)
        return f'<a href="{html.escape(target, quote=True)}">{html.escape(label)}</a>'

    return render


def _make_image_renderer(
    *,
    source_dir: Path,
    output_dir: Path | None,
    warned: set[tuple[str, str]],
) -> Callable[[str, str], str]:
    """图片 seam：http(s) 直出；其它 scheme（含 data:）与绝对路径拒绝落 src。

    相对图片保留原相对路径（不 copy 资产）；输出目录与来源不同旁时 stderr
    软告警一次（同名目标不重复告警）。
    """

    def render(alt: str, target: str) -> str:
        scheme = _scheme_of(target)
        if scheme is not None:
            if scheme in _SAFE_IMAGE_SCHEMES:
                return (
                    f'<img src="{html.escape(target, quote=True)}" '
                    f'alt="{html.escape(alt, quote=True)}" loading="lazy">'
                )
            return _image_ref(alt)
        if _is_absolute_local(target):
            return _image_ref(alt)
        if output_dir is not None and output_dir.resolve() != source_dir.resolve():
            key = (str(source_dir), target)
            if key not in warned:
                warned.add(key)
                print(
                    f"md2html: relative image {target!r} kept as-is; it may not "
                    f"resolve from output directory {output_dir}",
                    file=sys.stderr,
                )
        return (
            f'<img src="{html.escape(target, quote=True)}" '
            f'alt="{html.escape(alt, quote=True)}" loading="lazy">'
        )

    return render


# ── 建页与成文 ────────────────────────────────────────────


def render_page(
    text: str,
    *,
    link_renderer: Callable[[str, str], str],
    image_renderer: Callable[[str, str], str],
) -> MarkdownResult:
    """一页正文 → HTML + 章节表（wiki 渲染子集 + 表格滚动容器）。"""
    return render_markdown(
        text,
        link_renderer=link_renderer,
        image_renderer=image_renderer,
        heading_ids=True,
        collect_toc=True,
        table_wrapper_class="table-scroll",
    )


def build_pages(paths: Sequence[Path], *, output_dir: Path | None = None) -> list[Page]:
    """两段式建页：先渲染收集全部 heading id，再分配页 slug 并带链接改写重渲。

    页 slug 的 ``used`` 集合 = 全批 heading id ∪ ``{"md2html-nav"}``，保证
    bundle 内 DOM id 不碰撞（heading id 与页 id 各有归属）。
    """
    records: list[tuple[Path, str, str]] = []
    heading_ids: set[str] = set()
    for path in paths:
        text = read_page(path)
        title = page_title(path, text)
        probe = render_markdown(text, heading_ids=True)
        heading_ids.update(_ID_ATTR.findall(probe.html))
        records.append((path, text, title))

    used = heading_ids | {"md2html-nav"}
    slugs = [page_slug(title, used) for _, _, title in records]
    batch = {path.resolve(): slug for (path, _, _), slug in zip(records, slugs)}

    single = len(records) == 1
    warned: set[tuple[str, str]] = set()
    pages: list[Page] = []
    for (path, text, title), slug in zip(records, slugs):
        result = render_page(
            text,
            link_renderer=_make_link_renderer(
                batch=batch, source_dir=path.parent, single=single
            ),
            image_renderer=_make_image_renderer(
                source_dir=path.parent, output_dir=output_dir, warned=warned
            ),
        )
        toc = tuple(
            (int(entry["level"]), str(entry["id"]), str(entry["label"]))
            for entry in result.toc
        )
        pages.append(Page(path=path, title=title, slug=slug, html=result.html, toc=toc))
    return pages


def resolve_output(output: str | os.PathLike[str] | None, inputs: Sequence[Path]) -> Path:
    """输出路径规则（布局与路径解耦：1 页无侧栏，>1 页 bundle）。

    - ``--output`` 给定：已存在目录或以 ``os.sep`` 结尾 → 写入其中派生名
      （单文件输入 ``<stem>.html``，否则 ``index.html``）；否则即输出文件。
    - 缺省：恰一个文件输入 → 同目录 ``<stem>.html``；其余 → 输入共同目录下
      ``index.html``（共同目录退化到根时用 cwd）。
    """
    single_file = len(inputs) == 1 and inputs[0].is_file()
    if output is not None:
        raw = os.fspath(output)
        path = Path(output)
        if raw.endswith(os.sep) or (path.exists() and path.is_dir()):
            name = f"{inputs[0].stem}.html" if single_file else "index.html"
            return path / name
        return path
    if single_file:
        source = inputs[0]
        return source.parent / f"{source.stem}.html"
    candidates = [item if item.is_dir() else item.parent for item in inputs]
    try:
        base = Path(os.path.commonpath([str(item.resolve()) for item in candidates]))
    except ValueError:
        return Path.cwd() / "index.html"
    if str(base) == base.anchor:
        return Path.cwd() / "index.html"
    return base / "index.html"


def document_title(title: str | None, pages: Sequence[Page], output: Path) -> str:
    """``<title>``/顶栏标题三级：``--title`` → 单页页标题 → 输出名去连字符。"""
    if title:
        return title
    if len(pages) == 1:
        return pages[0].title
    return re.sub(r"-+", " ", output.stem).strip() or output.stem


_DOCUMENT_TEMPLATE = """\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
__STYLE__
</style>
</head>
<body>
<header class="md2html-topbar">__TOGGLE__<span class="md2html-topbar-title">__TITLE__</span></header>
__NAV__<main class="md2html-pages">
__ARTICLES__
</main>
__SCRIPT__
</body>
</html>
"""

# 与 wiki 导出按钮的自包含 HTML（wiki/assets/wiki.js 的 buildExportHtml）同款
# export-sheet 风格：正文元素规则逐条照抄；改那边记得同步这里。目录抽屉是
# export-sheet 没有的 chrome，用 wiki 色板 token（chrome/line/jade-soft）拼。
_STYLE = """\
* { box-sizing: border-box; }
body { margin: 0; background: #f5f4f0; color: #252a27; font-family: Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif; line-height: 1.75; }
.md2html-topbar { position: sticky; top: 0; z-index: 2; display: flex; align-items: center;
  gap: 12px; height: 3.5rem; padding: 0 24px;
  background: #f0f1ee; border-bottom: 1px solid #dcdeda;
  color: #252a27; font-weight: 600; }
.md2html-topbar-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.md2html-nav-toggle { flex: none; padding: 6px 12px; border: 1px solid #dcdeda;
  border-radius: 8px; background: #fafaf8; color: #252a27;
  font: inherit; font-size: 14px; cursor: pointer; }
.md2html-nav-toggle:hover { background: #e7e8e5; }
.md2html-nav { position: fixed; top: 3.5rem; left: 0; bottom: 0; width: 280px; z-index: 3;
  overflow-y: auto; padding: 16px 12px 32px;
  background: #fafaf8; border-right: 1px solid #dcdeda;
  box-shadow: 6px 0 18px rgba(37, 42, 39, 0.08); }
.md2html-nav[hidden] { display: none; }
.md2html-nav-title { margin: 14px 0 6px; padding: 0 10px; color: #929893; font-size: 12px;
  letter-spacing: 0.04em; }
.md2html-nav a { display: block; padding: 6px 10px; border-radius: 8px; color: #252a27;
  text-decoration: none; font-size: 14px; }
.md2html-nav a:hover { background: #e7e8e5; }
.md2html-nav a.current { background: #e2ebe6; color: #244b40; font-weight: 600; }
.md2html-nav a.md2html-nav-l3 { padding-left: 22px; font-size: 13px; color: #68706b; }
.md2html-pages { max-width: 760px; margin: 0 auto; padding: 48px 24px 64px; }
.md2html-page[hidden] { display: none; }
.md2html-page h1, .md2html-page h2, .md2html-page h3, .md2html-page h4,
.md2html-page h5, .md2html-page h6 { scroll-margin-top: 4.5rem; }
.md2html-page h1 { font-size: 30px; line-height: 1.3; margin: 18px 0 20px; }
.md2html-page h2 { font-size: 22px; margin: 36px 0 12px; }
.md2html-page h3 { font-size: 18px; margin: 28px 0 10px; }
.md2html-page p { margin: 12px 0; }
.md2html-page a { color: #244b40; }
.md2html-page blockquote { margin: 16px 0; padding: 4px 18px; border-left: 3px solid #b8c9c1; color: #68706b; }
.md2html-page img { max-width: 100%; }
.md2html-page pre { overflow-x: auto; padding: 14px; background: #fafaf8; border: 1px solid #dcdeda; border-radius: 10px; font-size: 13px; }
.md2html-page code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.92em; }
.md2html-page table { width: 100%; border-collapse: collapse; font-size: 14px; }
.md2html-page th, .md2html-page td { padding: 8px 10px; border: 1px solid #dcdeda; text-align: left; vertical-align: top; }
.md2html-page thead th { background: #e9ebe7; }
.md2html-page sup a { text-decoration: none; font-weight: 700; }
.table-scroll { overflow-x: auto; margin: 16px 0; }
.local-ref { color: #68706b; border-bottom: 1px dotted #929893; cursor: help; }
"""

_SCRIPT = """\
(function () {
  var pages = document.querySelectorAll(".md2html-page");
  if (!pages.length) return;
  var nav = document.getElementById("md2html-nav");
  var toggle = document.getElementById("md2html-nav-toggle");
  var pageLinks = document.querySelectorAll(".md2html-nav-pages a[data-page]");
  var outlines = document.querySelectorAll(".md2html-nav-outline[data-outline]");
  function setOpen(open) {
    if (!nav || !toggle) return;
    nav.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (toggle) toggle.addEventListener("click", function () { setOpen(nav.hidden); });
  if (nav) nav.addEventListener("click", function (event) {
    if (event.target.closest("a")) setOpen(false);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") setOpen(false);
  });
  function currentHost() {
    for (var i = 0; i < pages.length; i++) if (!pages[i].hidden) return pages[i];
    return pages[0];
  }
  function show(id) {
    var host = currentHost();
    var target = null;
    if (id) {
      if (id === host.id) target = host;
      else target = host.querySelector('[id="' + id + '"]') || document.getElementById(id);
    }
    if (!target) target = pages[0];
    var page = target.closest ? target.closest(".md2html-page") : target;
    if (!page) page = pages[0];
    for (var i = 0; i < pages.length; i++) pages[i].hidden = pages[i] !== page;
    for (var j = 0; j < pageLinks.length; j++)
      pageLinks[j].classList.toggle("current", pageLinks[j].getAttribute("data-page") === page.id);
    for (var k = 0; k < outlines.length; k++)
      outlines[k].hidden = outlines[k].getAttribute("data-outline") !== page.id;
    if (target !== page && target.scrollIntoView) target.scrollIntoView();
    else window.scrollTo(0, 0);
  }
  function route() {
    var raw = location.hash.replace(/^#/, "");
    var id = raw;
    try { id = decodeURIComponent(raw); } catch (err) { id = raw; }
    show(id);
  }
  window.addEventListener("hashchange", route);
  route();
})();
"""


def _nav_component(pages: Sequence[Page]) -> tuple[str, str]:
    """目录抽屉组件：多 md 页切换 + 当前页章节大纲同处一栏，返回 (开关, 抽屉)。

    无页可切且无章节时返回空串（单页纯正文保持无 chrome）；抽屉默认 ``hidden``。
    """
    multi = len(pages) > 1
    outlined = [page for page in pages if any(level >= 2 for level, _, _ in page.toc)]
    if not multi and not outlined:
        return "", ""
    parts: list[str] = []
    if multi:
        links = "\n".join(
            f'<a href="#{html.escape(page.slug, quote=True)}" '
            f'data-page="{html.escape(page.slug, quote=True)}">{html.escape(page.title)}</a>'
            for page in pages
        )
        parts.append(
            f'<div class="md2html-nav-pages">\n<p class="md2html-nav-title">页面</p>\n{links}\n</div>'
        )
    for index, page in enumerate(pages):
        entries = [(level, anchor, label) for level, anchor, label in page.toc if level >= 2]
        if not entries:
            continue
        links = "\n".join(
            f'<a class="md2html-nav-l{level}" href="#{html.escape(anchor, quote=True)}">'
            f"{html.escape(label)}</a>"
            for level, anchor, label in entries
        )
        hidden = "" if index == 0 else " hidden"
        parts.append(
            f'<div class="md2html-nav-outline" data-outline="{html.escape(page.slug, quote=True)}"{hidden}>'
            f'\n<p class="md2html-nav-title">章节</p>\n{links}\n</div>'
        )
    toggle = (
        '<button class="md2html-nav-toggle" id="md2html-nav-toggle" type="button" '
        'aria-expanded="false" aria-controls="md2html-nav">☰ 目录</button>'
    )
    nav = (
        '<nav class="md2html-nav" id="md2html-nav" hidden aria-label="目录">\n'
        + "\n".join(parts)
        + "\n</nav>\n"
    )
    return toggle, nav


def render_document(pages: Sequence[Page], title: str) -> str:
    """拼装最终 HTML。目录抽屉默认隐藏、不占正文版面；有抽屉才有路由脚本。

    同样输入幂等产出同样字节（无时间戳、无随机量）。
    """
    toggle_html, nav_html = _nav_component(pages)
    articles = "\n".join(
        f'<article class="md2html-page" id="{html.escape(page.slug, quote=True)}"'
        f'{"" if index == 0 else " hidden"}>\n{page.html}\n</article>'
        for index, page in enumerate(pages)
    )
    script_html = "" if not nav_html else f"<script>\n{_SCRIPT}</script>"
    return (
        _DOCUMENT_TEMPLATE.replace("__TITLE__", html.escape(title))
        .replace("__STYLE__", _STYLE)
        .replace("__TOGGLE__", toggle_html)
        .replace("__NAV__", nav_html)
        .replace("__ARTICLES__", articles)
        .replace("__SCRIPT__", script_html)
    )


# ── 编排 ──────────────────────────────────────────────────


def run(args: argparse.Namespace) -> int:
    """收集输入 → 解析输出 → 建页 → 渲染 → 原子落盘（``--open`` 开浏览器）。"""
    inputs = [Path(item) for item in args.inputs]
    output_arg: str | None = args.output
    try:
        paths = collect_inputs(
            inputs,
            recursive=bool(args.recursive),
            output=Path(output_arg) if output_arg else None,
        )
    except (OSError, ValueError) as exc:
        print(f"md2html: {exc}", file=sys.stderr)
        return 1

    out = resolve_output(output_arg, inputs)
    if out.exists() and not args.force:
        print(f"output already exists at {out}; pass --force to overwrite", file=sys.stderr)
        return 1

    try:
        pages = build_pages(paths, output_dir=out.parent)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"md2html: {exc}", file=sys.stderr)
        return 1

    document = render_document(pages, document_title(args.title, pages, out))
    try:
        atomic_write_text(out, document)
    except OSError as exc:
        print(f"md2html: {exc}", file=sys.stderr)
        return 1

    size = len(document.encode("utf-8"))
    print(f"wrote {out} ({len(pages)} pages, {size} bytes)")
    if args.open:
        webbrowser.open(out.resolve().as_uri())
    return 0
