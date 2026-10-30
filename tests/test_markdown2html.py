#!/usr/bin/env python3
"""md2html（wiki.py md2html / console script markdown2html）的行为契约。

纯函数层钉输入收集、输出命名、页 slug、链接/图片改写与安全红线（危险 scheme
绝不落 href）；端到端走 ``_entry.invoke("wiki.py", "md2html", ...)`` 覆盖
退出码、bundle 结构与 --force 幂等。
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from embodied_learning.wiki.publish import markdown as wiki_markdown  # noqa: E402
from embodied_learning.wiki.publish import md2html  # noqa: E402
from embodied_learning.wiki.publish.md2html import (  # noqa: E402
    Page,
    _make_image_renderer,
    _make_link_renderer,
    build_pages,
    collect_inputs,
    document_title,
    page_slug,
    page_title,
    read_page,
    render_document,
    resolve_output,
)
from _entry import invoke  # noqa: E402


SLUG_SAMPLES = (
    "UMI data usability",
    "4D 时空推理",
    "单目深度估计 SLAM",
    "LiDAR/SLAM-Calibration: A Survey",
    "  多余   空格  ",
    "!!!",
)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class CollectInputsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_mixed_inputs_keep_argument_order(self):
        file_b = _write(self.root / "b.md", "# B\n")
        directory = self.root / "dir"
        _write(directory / "z.md", "# Z\n")
        _write(directory / "a.md", "# A\n")
        got = collect_inputs([file_b, directory])
        # 目录内按文件名排序，整体保参数顺序
        self.assertEqual(got, [file_b, directory / "a.md", directory / "z.md"])

    def test_duplicates_keep_first_occurrence(self):
        first = _write(self.root / "a.md", "# A\n")
        _write(self.root / "dir" / "a.md", "# other\n")
        got = collect_inputs([first, first, self.root / "dir" / "a.md", first])
        self.assertEqual(got, [first, self.root / "dir" / "a.md"])

    def test_hidden_entries_are_skipped(self):
        directory = self.root / "dir"
        visible = _write(directory / "a.md", "# A\n")
        _write(directory / ".hidden.md", "# secret\n")
        _write(directory / ".cache" / "b.md", "# buried\n")
        self.assertEqual(collect_inputs([directory]), [visible])
        self.assertEqual(collect_inputs([directory], recursive=True), [visible])

    def test_recursive_finds_nested_markdown(self):
        top = _write(self.root / "dir" / "a.md", "# A\n")
        nested = _write(self.root / "dir" / "sub" / "b.md", "# B\n")
        self.assertEqual(collect_inputs([self.root / "dir"]), [top])
        self.assertEqual(
            collect_inputs([self.root / "dir"], recursive=True), [top, nested]
        )

    def test_non_markdown_extension_in_directory_is_skipped(self):
        keep = _write(self.root / "dir" / "a.md", "# A\n")
        _write(self.root / "dir" / "notes.txt", "text\n")
        self.assertEqual(collect_inputs([self.root / "dir"]), [keep])

    def test_explicit_non_markdown_file_is_an_error(self):
        other = _write(self.root / "notes.txt", "text\n")
        with self.assertRaises(ValueError):
            collect_inputs([other])

    def test_missing_input_is_an_error(self):
        with self.assertRaises(ValueError):
            collect_inputs([self.root / "nope.md"])

    def test_directory_without_markdown_is_an_error(self):
        empty = self.root / "empty"
        empty.mkdir()
        _write(empty / "notes.txt", "text\n")
        with self.assertRaises(ValueError):
            collect_inputs([empty])

    def test_output_never_swallows_an_input(self):
        source = _write(self.root / "a.md", "# A\n")
        _write(self.root / "b.md", "# B\n")
        with self.assertRaises(ValueError):
            collect_inputs([source], output=source)
        got = collect_inputs([source, self.root / "b.md"], output=source)
        self.assertEqual(got, [self.root / "b.md"])


class ResolveOutputTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_single_file_defaults_beside_source(self):
        source = _write(self.root / "docs" / "card.md", "# Card\n")
        self.assertEqual(
            resolve_output(None, [source]), self.root / "docs" / "card.html"
        )

    def test_directory_input_defaults_to_index_html(self):
        directory = self.root / "docs"
        _write(directory / "a.md", "# A\n")
        self.assertEqual(resolve_output(None, [directory]), directory / "index.html")

    def test_sibling_files_share_index_html(self):
        first = _write(self.root / "docs" / "a.md", "# A\n")
        second = _write(self.root / "docs" / "b.md", "# B\n")
        self.assertEqual(resolve_output(None, [first, second]), self.root / "docs" / "index.html")

    def test_scattered_inputs_fall_back_to_common_directory(self):
        first = _write(self.root / "x" / "a.md", "# A\n")
        second = _write(self.root / "y" / "b.md", "# B\n")
        self.assertEqual(resolve_output(None, [first, second]), self.root / "index.html")

    def test_explicit_output_file(self):
        source = _write(self.root / "a.md", "# A\n")
        self.assertEqual(
            resolve_output("build/custom.html", [source]),
            Path("build/custom.html"),
        )

    def test_output_directory_gets_derived_name(self):
        source = _write(self.root / "a.md", "# A\n")
        out_dir = self.root / "build"
        out_dir.mkdir()
        self.assertEqual(
            resolve_output(str(out_dir), [source]), out_dir / "a.html"
        )
        directory = self.root / "docs"
        _write(directory / "b.md", "# B\n")
        self.assertEqual(
            resolve_output(str(out_dir), [directory]), out_dir / "index.html"
        )

    def test_trailing_separator_means_directory(self):
        source = _write(self.root / "a.md", "# A\n")
        self.assertEqual(
            resolve_output(str(self.root / "out") + "/", [source]),
            self.root / "out" / "a.html",
        )


class PageSlugTest(unittest.TestCase):
    def test_matches_heading_slug_algorithm(self):
        # 契约：page_slug 与渲染器 heading slug 同算法（模块不 import 私有名，
        # 但等价性必须钉住，否则页锚点会在未来悄悄偏离）。
        for title in SLUG_SAMPLES:
            self.assertEqual(
                page_slug(title, set()),
                wiki_markdown._heading_slug(title, set()),
                title,
            )

    def test_cjk_is_preserved(self):
        self.assertEqual(page_slug("4D 时空推理", set()), "4d-时空推理")

    def test_duplicate_titles_get_numeric_suffix(self):
        used: set[str] = set()
        self.assertEqual(page_slug("Intro", used), "intro")
        self.assertEqual(page_slug("Intro", used), "intro-2")
        self.assertEqual(page_slug("Intro", used), "intro-3")

    def test_page_slug_avoids_heading_ids(self):
        used = {"intro", "md2html-nav"}
        self.assertEqual(page_slug("Intro", used), "intro-2")

    def test_empty_title_falls_back(self):
        self.assertEqual(page_slug("!!!", set()), "section")


class PageTitleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_frontmatter_title_wins(self):
        path = _write(self.root / "card.md", "---\ntitle: 卡片标题\n---\n# 正文标题\n")
        self.assertEqual(page_title(path, read_page(path)), "卡片标题")

    def test_first_heading_is_the_fallback(self):
        path = _write(self.root / "card.md", "# 正文标题\n\nbody\n")
        self.assertEqual(page_title(path, read_page(path)), "正文标题")

    def test_stem_is_the_last_resort(self):
        path = _write(self.root / "my-card.md", "no heading here\n")
        self.assertEqual(page_title(path, read_page(path)), "my-card")


class RendererTest(unittest.TestCase):
    def _link(self, *, batch=None, source_dir=Path("."), single=False):
        return _make_link_renderer(
            batch=batch or {}, source_dir=source_dir, single=single
        )

    def test_http_link_opens_in_new_tab(self):
        html_out = self._link()("arXiv", "https://arxiv.org/abs/2402.10329")
        self.assertIn('href="https://arxiv.org/abs/2402.10329"', html_out)
        self.assertIn('target="_blank"', html_out)
        self.assertIn('rel="noopener noreferrer"', html_out)

    def test_mailto_link_opens_in_new_tab(self):
        html_out = self._link()("mail", "mailto:a@example.com")
        self.assertIn('href="mailto:a@example.com"', html_out)

    def test_dangerous_protocol_never_emits_href(self):
        for target in ("javascript:alert(1)", "data:text/html,x", "vbscript:x"):
            html_out = self._link()("bad", target)
            self.assertNotIn("href=", html_out, target)
            self.assertNotIn("<a ", html_out, target)
            self.assertIn('class="local-ref"', html_out)

    def test_fragment_link_is_kept(self):
        html_out = self._link()("锚", "#sec-1")
        self.assertEqual(html_out, '<a href="#sec-1">锚</a>')

    def test_batch_markdown_link_rewrites_to_page_anchor(self):
        batch = {(Path("/docs") / "b.md").resolve(): "page-b"}
        html_out = self._link(batch=batch, source_dir=Path("/docs"))("去 B", "b.md")
        self.assertEqual(html_out, '<a href="#page-b">去 B</a>')

    def test_batch_link_drops_fragment(self):
        batch = {(Path("/docs") / "b.md").resolve(): "page-b"}
        html_out = self._link(batch=batch, source_dir=Path("/docs"))("去 B", "b.md#sec")
        self.assertEqual(html_out, '<a href="#page-b">去 B</a>')

    def test_out_of_batch_markdown_link_becomes_local_ref(self):
        html_out = self._link(source_dir=Path("/docs"))("批外", "other.md")
        self.assertNotIn("href=", html_out)
        self.assertIn('class="local-ref"', html_out)

    def test_single_mode_rewrites_markdown_to_html(self):
        html_out = self._link(single=True)("卡片", "card.md#sec")
        self.assertEqual(html_out, '<a href="card.html#sec">卡片</a>')

    def test_absolute_path_becomes_local_ref(self):
        for target in ("/etc/passwd", "~/notes.md"):
            html_out = self._link()("本地", target)
            self.assertNotIn("href=", html_out, target)

    def test_other_relative_target_is_kept(self):
        html_out = self._link()("讲义", "assets/lecture.pdf")
        self.assertEqual(html_out, '<a href="assets/lecture.pdf">讲义</a>')

    def test_remote_image_is_kept(self):
        render = _make_image_renderer(
            source_dir=Path("/docs"), output_dir=Path("/docs"), warned=set()
        )
        html_out = render("图", "https://example.com/a.png")
        self.assertIn('src="https://example.com/a.png"', html_out)
        self.assertIn('loading="lazy"', html_out)

    def test_relative_image_is_kept(self):
        render = _make_image_renderer(
            source_dir=Path("/docs"), output_dir=Path("/docs"), warned=set()
        )
        html_out = render("图", "assets/a.png")
        self.assertIn('src="assets/a.png"', html_out)

    def test_data_uri_image_is_rejected(self):
        render = _make_image_renderer(
            source_dir=Path("/docs"), output_dir=Path("/docs"), warned=set()
        )
        html_out = render("图", "data:image/png;base64,AAAA")
        self.assertNotIn("<img", html_out)
        self.assertIn('class="local-ref"', html_out)

    def test_moved_output_warns_once_per_relative_image(self):
        render = _make_image_renderer(
            source_dir=Path("/docs"), output_dir=Path("/elsewhere"), warned=set()
        )
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            render("图 1", "assets/a.png")
            render("图 2", "assets/a.png")
            render("图 3", "assets/b.png")
        self.assertEqual(stderr.getvalue().count("relative image"), 2)


class BuildPagesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_frontmatter_stripped_and_crlf_bom_handled(self):
        raw = b"\xef\xbb\xbf" + "---\r\ntitle: 卡片标题\r\n---\r\n# 正文\r\n\r\nbody\r\n".encode("utf-8")
        path = self.root / "card.md"
        path.write_bytes(raw)
        text = read_page(path)
        self.assertEqual(page_title(path, text), "卡片标题")
        pages = build_pages([path])
        self.assertNotIn("title: 卡片标题", pages[0].html)
        self.assertNotIn("\r", pages[0].html)
        self.assertIn("body", pages[0].html)

    def test_page_slug_never_collides_with_heading_ids(self):
        first = _write(self.root / "a.md", "# 安装\n\n[去 B](b.md)\n")
        second = _write(self.root / "b.md", "# 安装\n")
        pages = build_pages([first, second])
        slugs = {page.slug for page in pages}
        heading_ids = set()
        for page in pages:
            heading_ids.update(re.findall(r'\bid="([^"]+)"', page.html))
        self.assertEqual(len(slugs), 2)
        self.assertFalse(slugs & heading_ids)
        self.assertNotIn("md2html-nav", slugs | heading_ids)
        # 批内互链改写成页锚点
        self.assertIn(f'<a href="#{pages[1].slug}">去 B</a>', pages[0].html)

    def test_toc_is_collected_for_the_section_outline(self):
        path = _write(self.root / "a.md", "# 页标题\n\n## 小节 A\n\n### 子节\n\n## 小节 B\n")
        (page,) = build_pages([path])
        # toc 原样含 h1（渲染器 collect_toc 语义）；大纲渲染时才滤掉 h1
        self.assertEqual(
            page.toc,
            (
                (1, "页标题", "页标题"),
                (2, "小节-a", "小节 A"),
                (3, "子节", "子节"),
                (2, "小节-b", "小节 B"),
            ),
        )
        for _, anchor, _ in page.toc:
            self.assertIn(f'id="{anchor}"', page.html)


class RenderDocumentTest(unittest.TestCase):
    def _page(self, slug: str, title: str, body: str = "<p>x</p>", toc=()) -> Page:
        return Page(path=Path(f"{slug}.md"), title=title, slug=slug, html=body, toc=toc)

    def test_bundle_drawer_is_hidden_by_default(self):
        pages = [self._page("a", "A"), self._page("b", "B")]
        out = render_document(pages, "合集")
        self.assertIn('<nav class="md2html-nav" id="md2html-nav" hidden', out)
        self.assertIn('id="md2html-nav-toggle"', out)
        self.assertIn("<script>", out)
        self.assertEqual(len(re.findall(r'<article class="md2html-page"', out)), 2)
        self.assertEqual(len(re.findall(r"<article[^>]* hidden>", out)), 1)
        self.assertEqual(len(re.findall(r'<a href="#[^"]+" data-page="', out)), 2)

    def test_drawer_holds_page_list_and_section_outline_together(self):
        pages = [
            self._page(
                "a",
                "A",
                toc=((2, "a-sec", "A 第一节"), (3, "a-sub", "A 小节"), (2, "a-sec2", "A 第二节")),
            ),
            self._page("b", "B", toc=((2, "b-sec", "B 第一节"),)),
        ]
        out = render_document(pages, "合集")
        nav = re.search(r'<nav class="md2html-nav".*?</nav>', out, re.DOTALL).group(0)
        self.assertIn('<div class="md2html-nav-pages">', nav)
        self.assertIn('data-page="a"', nav)
        self.assertIn('data-page="b"', nav)
        self.assertIn('data-outline="a"', nav)
        self.assertIn('data-outline="b"', nav)
        self.assertIn('<a class="md2html-nav-l2" href="#a-sec">A 第一节</a>', nav)
        self.assertIn('<a class="md2html-nav-l3" href="#a-sub">A 小节</a>', nav)
        self.assertNotIn("md2html-nav-l1", nav)  # h1 是页标题，不进章节大纲
        outlines = re.findall(r'<div class="md2html-nav-outline"[^>]*>', out)
        self.assertEqual(len(outlines), 2)
        self.assertNotIn(" hidden", outlines[0])  # 初始只有首页章节块可见
        self.assertIn(" hidden", outlines[1])

    def test_single_page_without_sections_has_no_chrome(self):
        out = render_document([self._page("a", "A")], "单页")
        self.assertNotIn('id="md2html-nav"', out)
        self.assertNotIn('id="md2html-nav-toggle"', out)
        self.assertNotIn("<script>", out)
        self.assertEqual(re.findall(r"<article[^>]* hidden>", out), [])

    def test_single_page_with_sections_gets_outline_drawer(self):
        page = self._page("a", "A", toc=((2, "sec", "章节"),))
        out = render_document([page], "单页")
        self.assertIn('id="md2html-nav" hidden', out)
        self.assertIn('data-outline="a"', out)
        self.assertNotIn('class="md2html-nav-pages"', out)  # 单页无页切换
        self.assertIn("<script>", out)

    def test_document_title_priority(self):
        pages = [self._page("a", "A"), self._page("b", "B")]
        self.assertEqual(document_title("自定义", pages, Path("my-guide.html")), "自定义")
        self.assertEqual(document_title(None, [pages[0]], Path("x.html")), "A")
        self.assertEqual(document_title(None, pages, Path("my-guide.html")), "my guide")

    def test_render_document_is_idempotent(self):
        pages = [self._page("a", "A"), self._page("b", "B")]
        self.assertEqual(render_document(pages, "T"), render_document(pages, "T"))


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _run(self, argv: list[str]):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = invoke("wiki.py", "md2html", argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_single_file_writes_beside_source(self):
        source = _write(self.root / "card.md", "# 卡片\n\n正文\n")
        code, out, _ = self._run([str(source)])
        self.assertEqual(code, 0)
        self.assertIn("wrote", out)
        target = self.root / "card.html"
        self.assertTrue(target.is_file())
        html_text = target.read_text(encoding="utf-8")
        self.assertNotIn('id="md2html-nav"', html_text)
        self.assertIn("<h1 id=", html_text)

    def test_directory_becomes_bundle(self):
        directory = self.root / "docs"
        _write(directory / "a.md", "# A\n\n## A-1\n\n[去 B](b.md)\n")
        _write(directory / "b.md", "# B\n\n## B-1\n")
        code, _, _ = self._run([str(directory), "--output", str(self.root / "out.html")])
        self.assertEqual(code, 0)
        html_text = (self.root / "out.html").read_text(encoding="utf-8")
        nav_links = re.findall(r'<a href="#[^"]+" data-page="', html_text)
        article_tags = re.findall(r'<article class="md2html-page"[^>]*>', html_text)
        hidden = [tag for tag in article_tags if " hidden" in tag]
        self.assertEqual(len(nav_links), 2)
        self.assertEqual(len(article_tags), 2)
        self.assertEqual(len(hidden), 1)
        self.assertNotIn(" hidden", article_tags[0])
        # 目录抽屉默认隐藏、不占正文；页切换与章节大纲同组件
        self.assertIn('<nav class="md2html-nav" id="md2html-nav" hidden', html_text)
        self.assertIn('id="md2html-nav-toggle"', html_text)
        self.assertEqual(html_text.count('class="md2html-nav-outline"'), 2)
        self.assertEqual(len(re.findall(r'<div class="md2html-nav-outline"[^>]*>', html_text)), 2)
        self.assertIn(">A-1</a>", html_text)
        self.assertIn(">B-1</a>", html_text)

    def test_recursive_flag(self):
        directory = self.root / "docs"
        _write(directory / "a.md", "# A\n")
        _write(directory / "sub" / "b.md", "# B\n")
        code, _, _ = self._run(
            [str(directory), "--output", str(self.root / "flat.html")]
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            len(re.findall(r'<article class="md2html-page"', (self.root / "flat.html").read_text(encoding="utf-8"))),
            1,
        )
        code, _, _ = self._run(
            [str(directory), "--recursive", "--output", str(self.root / "deep.html")]
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            len(re.findall(r'<article class="md2html-page"', (self.root / "deep.html").read_text(encoding="utf-8"))),
            2,
        )

    def test_empty_directory_and_missing_input_exit_1(self):
        empty = self.root / "empty"
        empty.mkdir()
        code, _, err = self._run([str(empty)])
        self.assertEqual(code, 1)
        self.assertIn("no markdown files", err)
        code, _, err = self._run([str(self.root / "ghost.md")])
        self.assertEqual(code, 1)
        self.assertIn("input not found", err)

    def test_existing_output_requires_force_and_force_is_idempotent(self):
        source = _write(self.root / "card.md", "# 卡片\n")
        first, _, _ = self._run([str(source)])
        self.assertEqual(first, 0)
        target = self.root / "card.html"
        original = target.read_bytes()
        code, _, err = self._run([str(source)])
        self.assertEqual(code, 1)
        self.assertIn("pass --force", err)
        code, _, _ = self._run([str(source), "--force"])
        self.assertEqual(code, 0)
        code, _, _ = self._run([str(source), "--force"])
        self.assertEqual(code, 0)
        self.assertEqual(target.read_bytes(), original)

    def test_non_utf8_input_exits_1(self):
        source = self.root / "broken.md"
        source.write_bytes(b"\xff\xfe not utf-8 \x80\x81")
        code, _, err = self._run([str(source)])
        self.assertEqual(code, 1)
        self.assertIn("md2html:", err)

    def test_output_directory_gets_derived_names(self):
        source = _write(self.root / "card.md", "# 卡片\n")
        out_dir = self.root / "build"
        out_dir.mkdir()
        code, _, _ = self._run([str(source), "--output", str(out_dir)])
        self.assertEqual(code, 0)
        self.assertTrue((out_dir / "card.html").is_file())
        directory = self.root / "docs"
        _write(directory / "a.md", "# A\n")
        _write(directory / "b.md", "# B\n")
        code, _, _ = self._run([str(directory), "--output", str(out_dir) + "/"])
        self.assertEqual(code, 0)
        self.assertTrue((out_dir / "index.html").is_file())

    def test_title_flag(self):
        source = _write(self.root / "card.md", "# 卡片\n")
        code, _, _ = self._run(
            [str(source), "--output", str(self.root / "t.html"), "--title", "自定义标题"]
        )
        self.assertEqual(code, 0)
        self.assertIn("<title>自定义标题</title>", (self.root / "t.html").read_text(encoding="utf-8"))

    def test_sibling_files_default_to_shared_index(self):
        directory = self.root / "docs"
        _write(directory / "a.md", "# A\n")
        _write(directory / "b.md", "# B\n")
        code, _, _ = self._run([str(directory / "a.md"), str(directory / "b.md")])
        self.assertEqual(code, 0)
        self.assertTrue((directory / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
