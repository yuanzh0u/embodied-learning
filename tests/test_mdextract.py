#!/usr/bin/env python3
"""mdextract（wiki.py md2extract）的行为契约。

数据岛解析（extract_sources）与键安全（_safe_relative）是纯函数层；run() 层钉
默认输出目录、--force 碰撞策略与「校验失败零写入」的原子性；端到端走
``_entry.invoke("wiki.py", "md2extract", ...)``。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from embodied_learning.wiki.publish.mdextract import (  # noqa: E402
    _safe_relative,
    extract_sources,
)
from _entry import invoke  # noqa: E402


def _html_with_island(payload: dict[str, str]) -> str:
    body = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    return (
        "<!DOCTYPE html><html><body><main></main>"
        f'<script type="application/json" id="md2html-sources">{body}</script>'
        "</body></html>"
    )


class ExtractSourcesTest(unittest.TestCase):
    def test_island_parses_to_dict(self):
        got = extract_sources(_html_with_island({"a.md": "# A\n", "sub/b.md": "# B\n"}))
        self.assertEqual(got, {"a.md": "# A\n", "sub/b.md": "# B\n"})

    def test_script_close_in_source_surives(self):
        hostile = "# T\n\n</script><!-- x -->\n"
        got = extract_sources(_html_with_island({"a.md": hostile}))
        self.assertEqual(got, {"a.md": hostile})

    def test_missing_island_is_an_error(self):
        with self.assertRaises(ValueError):
            extract_sources("<html><body><p>no island</p></body></html>")

    def test_non_object_payload_is_an_error(self):
        body = json.dumps(["a.md"])
        text = f'<script type="application/json" id="md2html-sources">{body}</script>'
        with self.assertRaises(ValueError):
            extract_sources(text)

    def test_non_string_value_is_an_error(self):
        # JSON 对象键必是字符串，反例只剩值非字符串
        for payload in ('{"a.md": 1}', '{"a.md": null}', '{"a.md": ["x"]}'):
            text = f'<script type="application/json" id="md2html-sources">{payload}</script>'
            with self.assertRaises(ValueError):
                extract_sources(text)

    def test_unsafe_key_is_an_error(self):
        text = _html_with_island({"../escape.md": "# x\n"})
        with self.assertRaises(ValueError):
            extract_sources(text)


class SafeRelativeTest(unittest.TestCase):
    def test_accepts_plain_relative_keys(self):
        for key in ("README.md", "a/b.md", "sub/deep/x.markdown", "a-1_2.md"):
            self.assertTrue(_safe_relative(key), key)

    def test_rejects_unsafe_keys(self):
        for key in (
            "",
            " ",
            " a.md",
            "a.md ",
            "..",
            "../a.md",
            "a/../b.md",
            "/abs.md",
            "C:/x.md",
            "a\\b.md",
            "a/./b.md",
            "a//b.md",
            "a/",
        ):
            self.assertFalse(_safe_relative(key), key)


class RunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _write_html(self, payload: dict[str, str], name: str = "bundle.html") -> Path:
        path = self.root / name
        path.write_text(_html_with_island(payload), encoding="utf-8")
        return path

    def _run(self, argv: list[str]):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = invoke("wiki.py", "md2extract", argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_happy_path_writes_tree(self):
        html = self._write_html({"a.md": "# A\n", "sub/b.md": "# B\n"})
        code, out, err = self._run([str(html), "--output", str(self.root / "out")])
        self.assertEqual(code, 0, err)
        self.assertIn("extracted 2 markdown file(s)", out)
        self.assertEqual((self.root / "out" / "a.md").read_text(encoding="utf-8"), "# A\n")
        self.assertEqual((self.root / "out" / "sub" / "b.md").read_text(encoding="utf-8"), "# B\n")

    def test_default_output_is_md2extract_dir_beside_html(self):
        html = self._write_html({"a.md": "# A\n"})
        code, _, _ = self._run([str(html)])
        self.assertEqual(code, 0)
        self.assertTrue((self.root / "md2extract" / "a.md").is_file())

    def test_existing_target_requires_force_and_force_overwrites(self):
        html = self._write_html({"a.md": "# A\n"})
        out = self.root / "out"
        (out / "a.md").parent.mkdir(parents=True)
        (out / "a.md").write_text("old\n", encoding="utf-8")
        code, _, err = self._run([str(html), "--output", str(out)])
        self.assertEqual(code, 1)
        self.assertIn("pass --force", err)
        self.assertEqual((out / "a.md").read_text(encoding="utf-8"), "old\n")
        code, _, _ = self._run([str(html), "--output", str(out), "--force"])
        self.assertEqual(code, 0)
        self.assertEqual((out / "a.md").read_text(encoding="utf-8"), "# A\n")

    def test_collision_fails_whole_run_without_partial_writes(self):
        html = self._write_html({"a.md": "# A\n", "b.md": "# B\n"})
        out = self.root / "out"
        (out / "a.md").parent.mkdir(parents=True)
        (out / "a.md").write_text("old\n", encoding="utf-8")
        code, _, err = self._run([str(html), "--output", str(out)])
        self.assertEqual(code, 1)
        self.assertIn("already exist", err)
        self.assertFalse((out / "b.md").exists())  # 失败零写入

    def test_traversal_key_is_refused_without_writes(self):
        html = self._write_html({"a.md": "# A\n", "../escape.md": "# x\n"})
        code, _, err = self._run([str(html), "--output", str(self.root / "out")])
        self.assertEqual(code, 1)
        self.assertIn("unsafe source key", err)
        self.assertFalse((self.root / "out").exists())
        self.assertFalse((self.root / "escape.md").exists())

    def test_missing_island_exits_1(self):
        html = self.root / "plain.html"
        html.write_text("<html><body><p>hi</p></body></html>", encoding="utf-8")
        code, _, err = self._run([str(html)])
        self.assertEqual(code, 1)
        self.assertIn("md2extract:", err)

    def test_unreadable_input_exits_1(self):
        code, _, err = self._run([str(self.root / "ghost.html")])
        self.assertEqual(code, 1)
        self.assertIn("md2extract:", err)


if __name__ == "__main__":
    unittest.main()
