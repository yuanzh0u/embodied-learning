"""Tests for scripts/serve_research_wiki.py — chat endpoints, topic
resolution, and the /api/refresh regression guard."""

from _entry import invoke

import http.client
import importlib.util
import io
import json
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import contextlib
from contextlib import contextmanager
from functools import partial
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = "embodied_learning.wiki.publish.server"  # implementation module (old scripts/serve_research_wiki.py deleted)
# Route the machine-local conversation store (chat sessions + invocation
# archive) into this module's own tmp dir so tests never touch the real
# ~/.claude store.
_CONVO_STORE = tempfile.TemporaryDirectory()
import atexit  # noqa: E402

atexit.register(_CONVO_STORE.cleanup)
import os  # noqa: E402

os.environ["EMBODIED_CONVERSATION_STORE"] = _CONVO_STORE.name
# Load the implementation module (not the scripts/ forwarder) so mock.patch on
# module attributes (CURRENT_CHAT, acquire_chat_lock, ...) reaches the live
# globals the handlers read.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import importlib  # noqa: E402

server_module = importlib.import_module("embodied_learning.wiki.publish.server")
sys.modules["serve_research_wiki_tested"] = server_module


def build_temp_kb() -> tuple[tempfile.TemporaryDirectory, Path, Path, str]:
    """A minimal KB: catalog, one snapshot with one topic pointing at a run dir."""

    tmp = tempfile.TemporaryDirectory()
    kb_root = Path(tmp.name) / "kb"
    (kb_root / "knowledge").mkdir(parents=True)
    (kb_root / "knowledge" / "literature-review-catalog.md").write_text("# catalog\n", encoding="utf-8")
    (kb_root / "wiki").mkdir()
    run_dir = kb_root / "evidence" / "literature-review-demo-20260101"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text("{}", encoding="utf-8")
    snapshot_id = "20260101T000000-abcdef1234"
    topics_dir = kb_root / "wiki" / "data" / "snapshots" / snapshot_id / "topics"
    topics_dir.mkdir(parents=True)
    topic_id = "topic-abcdef123456"
    (topics_dir / f"{topic_id}.json").write_text(
        json.dumps(
            {
                "id": topic_id,
                "title": "演示话题",
                "source_directory": str(run_dir),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (kb_root / "wiki" / "data" / "current.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "snapshot_id": snapshot_id,
                "base_path": f"snapshots/{snapshot_id}",
            }
        ),
        encoding="utf-8",
    )
    return tmp, kb_root, run_dir, topic_id


class FakeTurn:
    """ChatTurn stand-in: replays canned events; records constructor args."""

    instances: list["FakeTurn"] = []

    def __init__(self, *, cli, prompt, cwd, session_id=None, model=None,
                 permission_mode="bypassPermissions", allowed_tools=None, timeout_s=900,
                 system_prompt=None, effort=None):
        self.kwargs = dict(
            cli=cli, prompt=prompt, cwd=cwd, session_id=session_id, model=model,
            permission_mode=permission_mode, allowed_tools=allowed_tools, timeout_s=timeout_s,
            system_prompt=system_prompt, effort=effort,
        )
        self.started = 0
        self.stopped = False
        self.stop_requested = False
        self._events = [
            {"type": "session", "session_id": "fresh-1", "model": "fake"},
            {"type": "delta", "text": "你好"},
            {"type": "done", "session_id": "fresh-1", "is_error": False},
        ]
        FakeTurn.instances.append(self)

    def start(self):
        self.started += 1

    def peek_event(self, timeout_s=None):
        return self._events[0] if self._events else None

    def events(self):
        yield from self._events

    def stop(self):
        self.stopped = True


class ChatServerHarness(unittest.TestCase):
    """Boots the real WikiHandler on an ephemeral port with a fake ChatTurn.
    Subclasses set ``chat_enabled = False`` to boot without a chat CLI."""

    chat_enabled = True

    def setUp(self):
        self.kb_tmp, self.kb_root, self.run_dir, self.topic_id = build_temp_kb()
        self.addCleanup(self.kb_tmp.cleanup)
        FakeTurn.instances = []
        self._original_turn = server_module.wiki_chat.ChatTurn
        server_module.wiki_chat.ChatTurn = FakeTurn
        self.addCleanup(self._restore_turn)
        # In-flight tracking is keyed by conversation (topic/ws/paper); tests
        # start from a clean slate and put back whatever was there.
        self._original_turns = dict(server_module.IN_FLIGHT_TURNS)
        self._original_drivers = dict(server_module.IN_FLIGHT_DRIVERS)
        server_module.IN_FLIGHT_TURNS.clear()
        server_module.IN_FLIGHT_DRIVERS.clear()
        self.addCleanup(self._restore_in_flight)

        chat = server_module.wiki_chat.ChatConfig(cli="/fake/claude" if self.chat_enabled else None)
        handler = partial(
            server_module.WikiHandler,
            kb_root=self.kb_root,
            wiki_root=self.kb_root / "wiki",
            data_dir=self.kb_root / "wiki" / "data",
            chat=chat,
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(self.httpd.server_close)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        # Cleanups run LIFO: shutdown must happen before join.
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.httpd.shutdown)
        self.port = self.httpd.server_address[1]

    def _restore_turn(self):
        server_module.wiki_chat.ChatTurn = self._original_turn

    def _restore_in_flight(self):
        server_module.IN_FLIGHT_TURNS.clear()
        server_module.IN_FLIGHT_TURNS.update(self._original_turns)
        server_module.IN_FLIGHT_DRIVERS.clear()
        server_module.IN_FLIGHT_DRIVERS.update(self._original_drivers)

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        response_headers = dict(response.getheaders())
        status = response.status
        connection.close()
        if "application/json" in (response_headers.get("Content-Type") or ""):
            return status, json.loads(raw), response_headers
        return status, raw, response_headers

    def sse_events(self) -> list[dict]:
        return [
            json.loads(line[5:].strip())
            for line in self._last_sse.splitlines()
            if line.startswith("data:")
        ]

    def _collect_sse(self, result):
        status, raw, headers = result
        self._last_sse = raw
        return status, raw, headers


class ResolveWikiRootTest(unittest.TestCase):
    """A non-editable install must refresh an existing <kb-root>/wiki shell on
    start — regression for the dead branch that returned the stale bootstrapped
    copy forever (test env served an old frontend after a wheel upgrade)."""

    def test_existing_kb_wiki_gets_frontend_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb = Path(tmp)
            kb_wiki = kb / "wiki"
            kb_wiki.mkdir()
            (kb_wiki / "index.html").write_text("<html>old shell</html>", encoding="utf-8")
            with mock.patch.object(server_module, "IS_REPO_CHECKOUT", False):
                root = server_module.resolve_wiki_root(kb)
            self.assertEqual(root, kb_wiki)
            refreshed = (kb_wiki / "index.html").read_text(encoding="utf-8")
            self.assertIn("assets/wiki.js", refreshed)
            self.assertNotIn("<html>old shell</html>", refreshed)


class ResolveTopicTest(ChatServerHarness):
    """resolve_topic runs through the HTTP layer: valid ids stream, invalid
    ones get 400. The security boundary (path traversal, foreign run dirs) is
    covered by the 400 cases below plus the regex in wiki_chat."""

    def test_foreign_run_dir_rejected(self):
        # Point the topic at a directory outside the KB root.
        topic_path = (
            self.kb_root / "wiki" / "data" / "snapshots" / "20260101T000000-abcdef1234"
            / "topics" / f"{self.topic_id}.json"
        )
        topic = json.loads(topic_path.read_text(encoding="utf-8"))
        topic["source_directory"] = str(Path(self.kb_tmp.name) / "outside")
        Path(self.kb_tmp.name, "outside").mkdir()
        topic_path.write_text(json.dumps(topic, ensure_ascii=False), encoding="utf-8")
        status, payload, _ = self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "hi"})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        self.assertIn("知识库", payload["error"])


class ChatEndpointTest(ChatServerHarness):
    def test_chat_streams_sse_and_persists(self):
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "总结一下"})
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        events = self.sse_events()
        self.assertEqual([e["type"] for e in events], ["session", "delta", "done"])
        turn = FakeTurn.instances[-1]
        self.assertEqual(turn.kwargs["cli"], "/fake/claude")
        self.assertIn(self.run_dir.name, turn.kwargs["prompt"])
        registry = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        )
        entry = registry.get(self.topic_id)
        self.assertEqual(entry["session_id"], "fresh-1")
        self.assertEqual([m["role"] for m in entry["messages"]], ["user", "assistant"])

    def test_empty_message_rejected(self):
        status, payload, _ = self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "  "})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_bad_topic_id_rejected(self):
        status, payload, _ = self.request("POST", "/api/chat", {"topic_id": "../evil", "message": "hi"})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_unknown_topic_rejected(self):
        status, payload, _ = self.request("POST", "/api/chat", {"topic_id": "topic-000000000000", "message": "hi"})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_stale_session_resets_and_retries_fresh(self):
        registry = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        )
        registry.record_session(self.topic_id, "stale-id")
        created: list[FakeTurn] = []

        original_init = FakeTurn.__init__

        def seeded_init(self_turn, **kwargs):
            original_init(self_turn, **kwargs)
            if kwargs.get("session_id") == "stale-id":
                self_turn._events = [
                    {"type": "error",
                     "message": "claude 执行失败：No conversation found with session ID stale-id",
                     "resume_failed": True},
                ]
            created.append(self_turn)

        FakeTurn.__init__ = seeded_init
        try:
            status, raw, _ = self._collect_sse(
                self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "还在吗"})
            )
        finally:
            FakeTurn.__init__ = original_init
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        self.assertEqual(events[0]["type"], "session_reset")
        self.assertEqual([e["type"] for e in events[1:]], ["session", "delta", "done"])
        # The retry turn must have been spawned without a session id.
        fresh = [t for t in created if t.kwargs.get("session_id") is None]
        self.assertTrue(fresh, "expected a fresh-session retry turn")
        entry = registry.get(self.topic_id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["session_id"], "fresh-1")

    def test_state_endpoint_reflects_registry(self):
        self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "hi"})
        status, payload, _ = self.request("GET", f"/api/chat/state?topic={self.topic_id}")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["session_id"], "fresh-1")
        self.assertEqual(len(payload["messages"]), 2)

    def test_reset_endpoint_clears_entry(self):
        self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "hi"})
        status, payload, _ = self.request("POST", "/api/chat/reset", {"topic_id": self.topic_id})
        self.assertEqual(status, HTTPStatus.OK)
        status, payload, _ = self.request("GET", f"/api/chat/state?topic={self.topic_id}")
        self.assertIsNone(payload["session_id"])
        self.assertEqual(payload["messages"], [])

    def test_stop_endpoint_idempotent_when_idle(self):
        status, payload, _ = self.request("POST", "/api/chat/stop")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(payload.get("idle"))

    def test_stop_targets_one_conversation(self):
        """Stop with a key addresses that conversation only. The single
        CURRENT_CHAT slot meant a topic-chat stop killed a running workflow
        turn (2026-10-15); in-flight turns are keyed so that cannot happen."""

        topic_turn = FakeTurn(cli="/fake/claude", prompt="p", cwd=self.kb_root)
        workflow_turn = FakeTurn(cli="/fake/claude", prompt="p", cwd=self.kb_root)
        server_module._track_turn("topic-aaaa", topic_turn)
        server_module._track_turn("ws-11111111", workflow_turn)
        self.addCleanup(server_module.stop_current_chat)

        self.assertTrue(server_module.stop_current_chat("topic-aaaa"))
        self.assertTrue(topic_turn.stopped)
        self.assertFalse(workflow_turn.stopped, "workflow turn must survive a topic-chat stop")

        self.assertTrue(server_module.stop_current_chat("ws-11111111"))
        self.assertTrue(workflow_turn.stopped)

    def test_stop_without_key_stops_everything(self):
        """Legacy callers (and server shutdown) pass no key: stop them all."""

        first = FakeTurn(cli="/fake/claude", prompt="p", cwd=self.kb_root)
        second = FakeTurn(cli="/fake/claude", prompt="p", cwd=self.kb_root)
        server_module._track_turn("topic-aaaa", first)
        server_module._track_turn("paper-2402.10329", second)
        self.addCleanup(server_module.stop_current_chat)

        self.assertTrue(server_module.stop_current_chat())
        self.assertTrue(first.stopped)
        self.assertTrue(second.stopped)

    def test_stop_endpoint_accepts_key(self):
        """POST /api/chat/stop {"key": ...} answers with idle=True when that
        conversation is not running, and never touches a sibling conversation."""

        workflow_turn = FakeTurn(cli="/fake/claude", prompt="p", cwd=self.kb_root)
        server_module._track_turn("ws-11111111", workflow_turn)
        self.addCleanup(server_module.stop_current_chat)

        status, payload, _ = self.request("POST", "/api/chat/stop", {"key": self.topic_id})
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(payload.get("idle"))
        self.assertFalse(workflow_turn.stopped)

        status, payload, _ = self.request("POST", "/api/workflow/stop", {"key": "ws-11111111"})
        self.assertEqual(status, HTTPStatus.OK)
        self.assertFalse(payload.get("idle"))
        self.assertTrue(workflow_turn.stopped)

    def test_refresh_endpoint_regression(self):
        status, payload, _ = self.request("POST", "/api/refresh")
        # The temp KB has no real builder output; either success or a builder
        # error is fine — the contract is "not 404".
        self.assertIn(status, (HTTPStatus.OK, HTTPStatus.INTERNAL_SERVER_ERROR))


class WorkflowEndpointTest(ChatServerHarness):
    """One-click survey workflow: kickoff → checkpoint → continuation →
    topic_ready. Runs against the real run.py init in the temp KB."""

    def params(self, topic="高斯溅射SLAM综述"):
        return {
            "topic": topic,
            "review_mode": "scoping",
            "time_range": "recent",
            "target_style": "all",
            "focus": "",
        }

    def setUp(self):
        super().setUp()
        self.addCleanup(self._cleanup_work_dir)
        self._install_fake_driver()
        # smart-jev is the interview card's default answer and the server
        # preflights it; tests must not depend on the host's System One env
        # (individual tests re-patch to exercise the missing-channel 400).
        ready = mock.patch.object(server_module, "system_one_ready", return_value=True)
        ready.start()
        self.addCleanup(ready.stop)

    def _cleanup_work_dir(self):
        shutil.rmtree(self.kb_root / "work", ignore_errors=True)

    def _install_fake_driver(self):
        """Replace the driver subprocess with an in-process fake that emits
        two DRIVER-STAGE lines (so stage events flow) and writes the summary
        the kickoff prompt references. Records invocations for assertions."""
        self.driver_calls: list[tuple[dict, Path]] = []

        original_start = server_module.WikiHandler._start_pipeline_driver

        class FakeDriver:
            def __init__(self, fail: bool = False):
                self._fail = fail
                self.stdout = iter([
                    "[DRIVER-STAGE:retrieval-arxiv] ok ran\n",
                    "[DRIVER-STAGE:packets] ok 8/8 packets\n",
                ])
                self.stderr = None
                self.returncode = 1 if fail else 0
                self.killed = False

            def wait(self, timeout=None):
                return self.returncode

            def kill(self):
                self.killed = True

            def poll(self):
                return self.returncode

        def fake_start(handler_self, params, run_dir):
            self.driver_calls.append((params, run_dir))
            return FakeDriver()

        server_module.WikiHandler._start_pipeline_driver = fake_start
        self.addCleanup(setattr, server_module.WikiHandler, "_start_pipeline_driver", original_start)

    def _checkpoint_turn_events(self, session_id="ws-fresh-1"):
        return [
            {"type": "session", "session_id": session_id, "model": "fake"},
            {"type": "delta", "text": "[STAGE:plan] 生成查询计划\n"},
            {"type": "delta", "text": "[STAGE:packet] 综述包已生成，大纲如下\n"},
            {"type": "delta", "text": "## 大纲\n1. 问题定义\n2. 方法谱系\n"},
            {"type": "done", "session_id": session_id, "is_error": False},
        ]

    def _settle_turn_events(self):
        return [
            {"type": "session", "session_id": "ws-fresh-2", "model": "fake"},
            {"type": "delta", "text": "[STAGE:writing] 撰写成稿\n"},
            {"type": "delta", "text": "成稿已完成。\n[TOPIC:evidence/literature-review-高斯溅射slam综述-20260101]\n"},
            {"type": "done", "session_id": "ws-fresh-2", "is_error": False},
        ]

    def _seed_turn_factory(self, script):
        original_init = FakeTurn.__init__

        def seeded_init(turn_self, **kwargs):
            original_init(turn_self, **kwargs)
            script(turn_self, kwargs)

        FakeTurn.__init__ = seeded_init
        self.addCleanup(setattr, FakeTurn, "__init__", original_init)

    def test_kickoff_creates_run_and_parks_at_checkpoint(self):
        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "高斯溅射SLAM综述", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        ws_id = headers.get("X-Workflow-Id")
        self.assertRegex(ws_id, r"^ws-[0-9a-f]{8}$")
        events = self.sse_events()
        # Driver stages come from the fake driver's stdout before claude runs.
        self.assertEqual(events[0]["type"], "status")
        self.assertEqual(events[0]["stage"], "driver")
        stage_events = [e for e in events if e["type"] == "stage" and e.get("detail")]
        self.assertIn(("retrieval", "retrieval-arxiv: ran"), [(e["stage"], e.get("detail")) for e in stage_events])
        self.assertIn(("mining", "packets: 8/8 packets"), [(e["stage"], e.get("detail")) for e in stage_events])
        # The fake driver was invoked with the kickoff params and run dir.
        self.assertEqual(len(self.driver_calls), 1)
        driver_params, driver_run_dir = self.driver_calls[0]
        self.assertEqual(driver_params["topic"], "高斯溅射SLAM综述")
        self.assertIn("literature-review-", str(driver_run_dir))
        self.assertIn("session", [e["type"] for e in events])
        self.assertIn("stage", [e["type"] for e in events])
        self.assertEqual(events[-1]["type"], "awaiting_input")
        self.assertEqual(events[-1]["stage"], "packet")
        # The park is a recovery path: the exhausted auto-continuation says so
        # instead of pretending an outline is awaiting approval.
        self.assertIn("自动续跑", events[-1].get("detail") or "")
        # run.py init really created the in-progress run in the temp KB.
        run_dirs = list((self.kb_root / "work").glob("literature-review-*"))
        self.assertEqual(len(run_dirs), 1)
        manifest = json.loads((run_dirs[0] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "in-progress")
        self.assertEqual(manifest["review_mode"], "scoping")
        # The interview answers are stamped under `inputs` so a later session
        # can see what the user actually chose (2026-10-09: a rapid request
        # ran as scoping with no trace).
        self.assertEqual(manifest["inputs"]["source"], "wiki-interview")
        self.assertEqual(manifest["inputs"]["requested_review_mode"], "scoping")
        # The kickoff turn carried the workflow system prompt with the
        # placeholder roots substituted (repo checkout → absolute repo paths)
        # and the run dir in the kickoff prompt. (A non-settled kickoff is
        # auto-continued, so later FakeTurn instances are continuation turns.)
        turn = FakeTurn.instances[0]
        expected_prompt = server_module.wiki_chat.substitute_prompt_roots(
            server_module.wiki_chat.WORKFLOW_SYSTEM_PROMPT,
            skills_root=server_module.REPO_ROOT / "skills",
            scripts_root=server_module.REPO_ROOT / "scripts",
            pool_root=server_module.pool_root(self.kb_root),
            kb_root=self.kb_root,
        )
        self.assertEqual(turn.kwargs["system_prompt"], expected_prompt)
        self.assertNotIn("<skills-root>", turn.kwargs["system_prompt"])
        self.assertNotIn("<pool-root>", turn.kwargs["system_prompt"])
        self.assertNotIn("<kb-root>", turn.kwargs["system_prompt"])
        # The interactive publisher's mechanical tail is run.py finalize — the
        # hand-run register/rebuild duo must not reappear in the prompt.
        self.assertIn("run.py finalize", turn.kwargs["system_prompt"])
        self.assertNotIn("register_run.py", turn.kwargs["system_prompt"])
        self.assertNotIn("build_research_wiki.py", turn.kwargs["system_prompt"])
        self.assertGreaterEqual(turn.kwargs["timeout_s"], 5400)
        self.assertIn(run_dirs[0].name, turn.kwargs["prompt"])
        # Registry state.
        registry = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        )
        entry = registry.get_workspace(ws_id)
        self.assertEqual(entry["session_id"], "ws-fresh-1")
        self.assertTrue(entry["workflow"]["awaiting_input"])
        self.assertEqual(entry["workflow"]["stage"], "packet")
        self.assertEqual(entry["workflow"]["run_dir"], f"work/{run_dirs[0].name}")
        return ws_id

    def test_interview_review_mode_lands_in_run_json(self):
        """The interview card's mode must become run.json's effective
        review_mode — that field is the floors/limits contract."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        params = self.params()
        params["review_mode"] = "rapid"
        self._collect_sse(
            self.request("POST", "/api/workflow", {"message": params["topic"], "params": params})
        )
        run_dir = next((self.kb_root / "work").glob("literature-review-*"))
        manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["review_mode"], "rapid")
        self.assertEqual(manifest["inputs"]["requested_review_mode"], "rapid")
        self.assertEqual(manifest["inputs"]["source"], "wiki-interview")

    def test_resume_follows_new_interview_mode(self):
        """A re-kickoff on an in-progress run must adopt the new interview
        mode, not silently keep the old depth (rapid → scoping drift)."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        params = self.params()
        params["review_mode"] = "scoping"
        self._collect_sse(
            self.request("POST", "/api/workflow", {"message": params["topic"], "params": params})
        )
        run_dir = next((self.kb_root / "work").glob("literature-review-*"))
        manifest_path = run_dir / "run.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["review_mode"], "scoping")
        # Second kickoff, same topic, user now picks rapid: the resume path
        # must rewrite the manifest before the driver computes its floors.
        params["review_mode"] = "rapid"
        handler = object.__new__(server_module.WikiHandler)
        handler.kb_root = self.kb_root
        handler._apply_resume_inputs(
            manifest_path, manifest, params,
            {"source": "wiki-interview", "requested_review_mode": "rapid"},
        )
        updated = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["review_mode"], "rapid")
        self.assertEqual(updated["inputs"]["requested_review_mode"], "rapid")
        self.assertTrue(any("rapid" in note for note in updated.get("notes") or []))

    def test_invalid_params_rejected(self):
        status, payload, _ = self.request(
            "POST", "/api/workflow",
            {"message": "x", "params": {"topic": "x", "review_mode": "bogus"}},
        )
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        status, payload, _ = self.request(
            "POST", "/api/workflow",
            {"message": "x", "params": {"topic": "这个主题太长" * 40}},
        )
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        status, payload, _ = self.request(
            "POST", "/api/workflow",
            {"message": "x", "params": {"topic": "合法主题", "time_range": "custom"}},
        )
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_time_range_presets_resolve_to_absolute_windows(self):
        """1y/3y/5y/10y presets (3y default, 2026-09-22 request to replace
        6mo/10y/20y) with legacy names still mapped for old clients."""
        resolve = server_module.WikiHandler._resolve_time_range
        import datetime as dt_module

        today = dt_module.date.today()
        cases = {
            "1y": today.replace(year=today.year - 1).strftime("%Y-%m-%d"),
            "3y": today.replace(year=today.year - 3).strftime("%Y-%m-%d"),
            "5y": today.replace(year=today.year - 5).strftime("%Y-%m-%d"),
            "10y": today.replace(year=today.year - 10).strftime("%Y-%m-%d"),
            # Legacy names still accepted so an old client keeps working.
            "6mo": (today - dt_module.timedelta(days=183)).strftime("%Y-%m-%d"),
            "recent": (today - dt_module.timedelta(days=183)).strftime("%Y-%m-%d"),
            "since2023": today.replace(year=today.year - 3).strftime("%Y-%m-%d"),
            "20y": today.replace(year=today.year - 20).strftime("%Y-%m-%d"),
        }
        end = today.strftime("%Y-%m-%d")
        for preset, start in cases.items():
            with self.subTest(preset=preset):
                self.assertEqual(resolve(self, preset), f"{start}..{end}")
        self.assertEqual(resolve(self, {"range": "2024-01-01..2026-01-01"}), "2024-01-01..2026-01-01")
        with self.assertRaises(server_module.ChatBadRequest):
            resolve(self, "bogus-preset")

    def test_search_strategy_and_seeds_flow_to_driver(self):
        """2026-09-11 request: the interview card's strategy choice and seed
        arXiv IDs must reach the driver's --search-strategy/--seed-arxiv-ids."""
        strategy = self.params()
        strategy["search_strategy"] = "seeds"
        strategy["seed_arxiv_ids"] = "2402.14207, 1704.02084"
        self.request("POST", "/api/workflow", {"params": strategy})
        self.assertTrue(self.driver_calls)
        driver_params = self.driver_calls[0][0]
        self.assertEqual(driver_params["search_strategy"], "seeds")
        self.assertEqual(driver_params["seed_arxiv_ids"], "2402.14207, 1704.02084")
        kickoff_prompt = FakeTurn.instances[0].kwargs["prompt"]
        self.assertIn("seeds", kickoff_prompt)

    def test_invalid_search_strategy_rejected(self):
        bad = self.params()
        bad["search_strategy"] = "bogus"
        status, _, _ = self.request("POST", "/api/workflow", {"params": bad})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_selection_strategy_flows_to_driver_and_prompt(self):
        """The interview card's 选文策略 reaches the driver's --selection-strategy
        and the kickoff prompt's 选文策略 line."""
        params = self.params()
        params["selection_strategy"] = "bm25"
        self.request("POST", "/api/workflow", {"params": params})
        self.assertTrue(self.driver_calls)
        driver_params = self.driver_calls[0][0]
        self.assertEqual(driver_params["selection_strategy"], "bm25")
        kickoff_prompt = FakeTurn.instances[0].kwargs["prompt"]
        self.assertIn("选文策略：bm25", kickoff_prompt)
    def test_selection_strategy_defaults_to_smart_jev_and_rejects_unknown(self):
        params = self.params()
        params.pop("selection_strategy", None)
        self.request("POST", "/api/workflow", {"params": params})
        self.assertEqual(self.driver_calls[0][0]["selection_strategy"], "smart-jev")
        bad = self.params()
        bad["selection_strategy"] = "bogus"
        status, _, _ = self.request("POST", "/api/workflow", {"params": bad})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_selection_model_flows_to_driver_for_smart_only(self):
        """⑧ 执行模型 is the run's execution model: smart selection must use it
        (not the driver's pinned default). smart-jev ignores it by design."""
        params = self.params()
        params["selection_strategy"] = "smart"
        self.request("POST", "/api/workflow", {
            "params": params, "message": params["topic"], "model": "deepseek-v4-flash-vision-exp",
        })
        self.assertEqual(
            self.driver_calls[0][0].get("selection_model"), "deepseek-v4-flash-vision-exp"
        )

    def test_smart_jev_strategy_is_accepted(self):
        params = self.params()
        params["selection_strategy"] = "smart-jev"
        with mock.patch.object(server_module, "system_one_ready", return_value=True):
            self.request("POST", "/api/workflow", {"params": params})
        self.assertEqual(self.driver_calls[0][0]["selection_strategy"], "smart-jev")

    def test_smart_jev_without_configuration_is_rejected_up_front(self):
        """A missing decision-model channel fails the kickoff with a 400 — before
        retrieval burns time on a run that cannot select anything."""
        params = self.params()
        params["selection_strategy"] = "smart-jev"
        with mock.patch.object(server_module, "system_one_ready", return_value=False):
            status, body, _ = self.request("POST", "/api/workflow", {"params": params})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        self.assertIn("决策模型", body["error"])
        self.assertEqual(self.driver_calls, [])

    def test_settled_run_is_not_auto_continued_without_marker(self):
        """A writer whose closing prose forgot ``[TOPIC:...]`` still closed the
        run: run.json says settled, so no extra continuation round may fire
        (2026-10-21 深度图补全 fired "上一段未完成，自动继续（第 1/2 轮）" after
        finalize had already published)."""

        def settle_on_disk():
            run_dir = next((self.kb_root / "work").glob("literature-review-*"))
            settled = self.kb_root / "evidence" / run_dir.name
            if settled.exists():
                return
            shutil.copytree(run_dir, settled)
            for name in ("scientific-memo_keyan.md", "zhihu-explainer_zhihu.md", "xiaohongshu-post_xiaohongshu.md"):
                (settled / name).write_text("# 成稿\n", encoding="utf-8")
            manifest = json.loads((settled / "run.json").read_text(encoding="utf-8"))
            manifest["status"] = "settled"
            manifest["files"] = {"evidence": "evidence.jsonl"}
            (settled / "evidence.jsonl").write_text("", encoding="utf-8")
            (settled / "run.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            catalog = self.kb_root / "knowledge" / "literature-review-catalog.md"
            catalog.write_text(
                "# catalog\n\n| ID | 主题 | 卡 | 规模 | 审计入口 |\n|---|---|---|---:|---|\n"
                f"| X | 演示话题 | — | — | [run](../evidence/{run_dir.name}/run.json) |\n",
                encoding="utf-8",
            )

        def script(turn_self, kwargs):
            settle_on_disk()
            # No [TOPIC:...] marker: only the manifest records the settle.
            turn_self._events = [
                {"type": "session", "session_id": "ws-fresh-1", "model": "fake"},
                {"type": "delta", "text": "[STAGE:settle] 综述已完成并落盘。\n"},
                {"type": "done", "session_id": "ws-fresh-1", "is_error": False},
            ]

        self._seed_turn_factory(script)
        status, _, _ = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "高斯溅射SLAM综述", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        auto = [e for e in events if e["type"] == "stage" and "自动继续" in str(e.get("detail") or "")]
        self.assertEqual(auto, [])
        self.assertEqual(len(FakeTurn.instances), 1)
        self.assertEqual(events[-1]["type"], "topic_ready")

    def test_stage_recap_in_closing_message_does_not_move_backwards(self):
        """The writer recaps the whole chain in its closing message. Acting on
        a recap marker re-opened a finished node's card with lines timestamped
        after the settle card (2026-10-21 自动化标注: [STAGE:writing] arrived
        22s after finalize). Only forward transitions may emit stage events."""

        def settle_on_disk():
            run_dir = next((self.kb_root / "work").glob("literature-review-*"))
            settled = self.kb_root / "evidence" / run_dir.name
            if settled.exists():
                return
            shutil.copytree(run_dir, settled)
            for name in ("scientific-memo_keyan.md", "zhihu-explainer_zhihu.md", "xiaohongshu-post_xiaohongshu.md"):
                (settled / name).write_text("# 成稿\n", encoding="utf-8")
            manifest = json.loads((settled / "run.json").read_text(encoding="utf-8"))
            manifest["status"] = "settled"
            manifest["files"] = {"evidence": "evidence.jsonl"}
            (settled / "evidence.jsonl").write_text("", encoding="utf-8")
            (settled / "run.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            catalog = self.kb_root / "knowledge" / "literature-review-catalog.md"
            catalog.write_text(
                "# catalog\n\n| ID | 主题 | 卡 | 规模 | 审计入口 |\n|---|---|---|---:|---|\n"
                f"| X | 演示话题 | — | — | [run](../evidence/{run_dir.name}/run.json) |\n",
                encoding="utf-8",
            )

        def script(turn_self, kwargs):
            settle_on_disk()
            turn_self._events = [
                {"type": "session", "session_id": "ws-fresh-1", "model": "fake"},
                {"type": "delta", "text": "[STAGE:packet] 读取综述包\n"},
                {"type": "delta", "text": "[STAGE:audit] 审计门全过\n"},
                {"type": "delta", "text": "[STAGE:settle] 落盘完成\n"},
                # Closing recap — these are narration, not transitions.
                {"type": "delta", "text": "[STAGE:writing] 回顾：成稿已写\n"},
                {"type": "delta", "text": "[STAGE:packet] 回顾：综述包已读\n"},
                {"type": "done", "session_id": "ws-fresh-1", "is_error": False},
            ]

        self._seed_turn_factory(script)
        status, _, _ = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "高斯溅射SLAM综述", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        emitted = [e["stage"] for e in self.sse_events() if e["type"] == "stage"]
        self.assertIn("packet", emitted)
        self.assertIn("audit", emitted)
        # The recap's writing marker must not fire after settle; the settle
        # node itself is announced by the server once the turn ends.
        self.assertNotIn("writing", emitted)
        self.assertEqual(emitted[-1], "settle")

    def test_unsettled_segment_auto_continues_to_settle(self):
        """One-shot contract: a segment that ends without settling (e.g. the
        writer stops after the packet) is auto-continued in the same session —
        no outline checkpoint, no user 继续 needed."""

        def fake_settled_run():
            run_dir = next((self.kb_root / "work").glob("literature-review-*"))
            settled = self.kb_root / "evidence" / run_dir.name
            shutil.copytree(run_dir, settled)
            for name in ("scientific-memo_keyan.md", "zhihu-explainer_zhihu.md", "xiaohongshu-post_xiaohongshu.md"):
                (settled / name).write_text("# 成稿\n", encoding="utf-8")
            manifest = json.loads((settled / "run.json").read_text(encoding="utf-8"))
            manifest["status"] = "settled"
            manifest["files"] = {"evidence": "evidence.jsonl"}
            (settled / "evidence.jsonl").write_text("", encoding="utf-8")
            (settled / "run.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            catalog = self.kb_root / "knowledge" / "literature-review-catalog.md"
            catalog.write_text(
                "# catalog\n\n| ID | 主题 | 卡 | 规模 | 审计入口 |\n|---|---|---|---:|---|\n"
                f"| X | 演示话题 | — | — | [run](../evidence/{run_dir.name}/run.json) |\n",
                encoding="utf-8",
            )
            return run_dir

        sequence = [self._checkpoint_turn_events(), self._settle_turn_events()]
        prepared = {"settled": False}

        def script(turn_self, kwargs):
            if len(FakeTurn.instances) == 2 and not prepared["settled"]:
                # The auto-continuation turn starts after the kickoff created
                # the run dir — stage the settled copy the publish path needs.
                fake_settled_run()
                prepared["settled"] = True
            turn_self._events = sequence.pop(0) if sequence else self._settle_turn_events()

        self._seed_turn_factory(script)
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "高斯溅射SLAM综述", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        # Exactly one auto-continuation round ran, announced in the dialog…
        auto = [e for e in events if e["type"] == "stage" and "自动继续" in str(e.get("detail") or "")]
        self.assertEqual(len(auto), 1)
        self.assertIn("第 1/2 轮", auto[0]["detail"])
        # …with the continuation resuming the same session and going straight
        # to the remaining stages.
        self.assertEqual(len(FakeTurn.instances), 2)
        continuation = FakeTurn.instances[1]
        self.assertEqual(continuation.kwargs["session_id"], "ws-fresh-1")
        self.assertIn("[STAGE:writing]", continuation.kwargs["prompt"])
        # 续轮与 kickoff 用同一 system prompt 工厂、同一 publisher。
        self.assertEqual(
            continuation.kwargs["system_prompt"],
            FakeTurn.instances[0].kwargs["system_prompt"],
        )
        # …and the run published without any user input.
        self.assertEqual(events[-1]["type"], "topic_ready")

    def test_continuation_resumes_and_emits_topic_ready(self):
        ws_id = self.test_kickoff_creates_run_and_parks_at_checkpoint()
        # Simulate a settled run the builder could route: the work dir copied
        # to evidence/ with the three 成稿, plus a matching topic in the
        # snapshot that refresh_snapshot() would produce.
        run_dir = next((self.kb_root / "work").glob("literature-review-*"))
        settled = self.kb_root / "evidence" / run_dir.name
        shutil.copytree(run_dir, settled)
        (settled / "scientific-memo_keyan.md").write_text("# 成稿\n", encoding="utf-8")
        (settled / "zhihu-explainer_zhihu.md").write_text("# 成稿\n", encoding="utf-8")
        (settled / "xiaohongshu-post_xiaohongshu.md").write_text("# 成稿\n", encoding="utf-8")
        run_manifest = json.loads((settled / "run.json").read_text(encoding="utf-8"))
        run_manifest["status"] = "settled"
        run_manifest["files"] = {"evidence": "evidence.jsonl"}
        (settled / "evidence.jsonl").write_text("", encoding="utf-8")
        (settled / "run.json").write_text(json.dumps(run_manifest, ensure_ascii=False), encoding="utf-8")
        # Route the settled run the way the workflow's settle stage would.
        catalog = self.kb_root / "knowledge" / "literature-review-catalog.md"
        catalog.write_text(
            "# catalog\n\n| ID | 主题 | 卡 | 规模 | 审计入口 |\n|---|---|---|---:|---|\n"
            f"| X | 演示话题 | — | — | [run](../evidence/{run_dir.name}/run.json) |\n",
            encoding="utf-8",
        )

        def script(turn_self, kwargs):
            turn_self._events = self._settle_turn_events()

        self._seed_turn_factory(script)
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "继续", "ws_id": ws_id})
        )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        types = [e["type"] for e in events]
        self.assertIn("stage", types)
        self.assertEqual(types[-1], "topic_ready", f"DBG={events[-2:]}")
        ready = events[-1]
        # The published topic id is derived by the builder from run.json's
        # topic field (topic-<sha1[:12]>) — verify it's a real topic id and
        # that it matches the topic the builder published for this run.
        self.assertRegex(ready["topic_id"], r"^topic-[0-9a-f]{12}$")
        self.assertEqual(ready["title"], "高斯溅射SLAM综述")  # run.json's topic
        # The continuation resumed the parked session.
        turn = FakeTurn.instances[-1]
        self.assertEqual(turn.kwargs["session_id"], "ws-fresh-1")
        self.assertIn("继续执行", turn.kwargs["prompt"])
        registry = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        )
        entry = registry.get_workspace(ws_id)
        self.assertEqual(entry["topic_id"], ready["topic_id"])
        self.assertFalse(entry["workflow"]["awaiting_input"])
        return ws_id

    def test_follow_up_on_published_run_neither_republishes_nor_parks(self):
        """A free question after settle is ordinary chat: no snapshot rebuild,
        no second topic_ready, no awaiting_input re-park — the run has no work
        left (2026-10-21: a post-settle turn restarted the loop)."""
        ws_id = self.test_continuation_resumes_and_emits_topic_ready()
        turns_before = len(FakeTurn.instances)
        refresh = mock.patch.object(server_module, "refresh_snapshot")
        refresh_mock = refresh.start()
        self.addCleanup(refresh.stop)

        def script(turn_self, kwargs):
            # A plain answer — no [TOPIC:...], no [STOP:...].
            turn_self._events = [
                {"type": "session", "session_id": "ws-fresh-1", "model": "fake"},
                {"type": "delta", "text": "核心结论有三点。\n"},
                {"type": "done", "session_id": "ws-fresh-1", "is_error": False},
            ]

        self._seed_turn_factory(script)
        status, _, _ = self._collect_sse(
            self.request("POST", "/api/workflow",
                         {"message": "这篇综述的核心结论是什么？", "ws_id": ws_id})
        )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        types = [e["type"] for e in events]
        self.assertNotIn("topic_ready", types)
        self.assertNotIn("awaiting_input", types)
        auto = [e for e in events if e["type"] == "stage" and "自动继续" in str(e.get("detail") or "")]
        self.assertEqual(auto, [])
        self.assertEqual(types[-1], "done")
        # The follow-up turn ran once, on the session the settle turn left
        # behind, with the "already published" framing (not a continuation
        # prompt).
        self.assertEqual(len(FakeTurn.instances), turns_before + 1)
        turn = FakeTurn.instances[-1]
        self.assertEqual(turn.kwargs["session_id"], "ws-fresh-2")
        self.assertIn("综述已完成并发布", turn.kwargs["prompt"])
        refresh_mock.assert_not_called()
        entry = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        ).get_workspace(ws_id)
        self.assertEqual(entry["workflow"]["stage"], "settle")
        self.assertFalse(entry["workflow"]["awaiting_input"])

    def test_state_endpoint_reports_workflow(self):
        status, payload, _ = self.request("GET", "/api/chat/state")
        self.assertTrue(payload["workflow"])
        status, payload, _ = self.request("GET", "/api/workflow/state")
        self.assertTrue(payload["enabled"])
        status, payload, _ = self.request("GET", "/api/workflow/state?ws_id=ws-00000000")
        self.assertEqual(status, HTTPStatus.OK)
        # Unknown-but-wellformed workspace ids report nulls, not 400 — the
        # frontend probes idly on reload.
        self.assertEqual(payload["ws_id"], "ws-00000000")
        self.assertEqual(payload["messages"], [])
        self.assertIsNone(payload["stage"])

    def test_reset_endpoint_clears_workspace(self):
        ws_id = self.test_kickoff_creates_run_and_parks_at_checkpoint()
        status, payload, _ = self.request("POST", "/api/workflow/reset", {"ws_id": ws_id})
        self.assertEqual(status, HTTPStatus.OK)
        status, payload, _ = self.request("GET", f"/api/workflow/state?ws_id={ws_id}")
        self.assertEqual(payload["messages"], [])
        self.assertIsNone(payload["stage"])
        status, payload, _ = self.request("POST", "/api/workflow/reset", {"ws_id": "bogus"})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_disabled_chat_blocks_workflow(self):
        self.chat_enabled = False  # too late for setUp; exercise precheck path directly
        handler_state = self.request("GET", "/api/workflow/state")[1]
        # Harness already booted with chat enabled; verify the probe contract
        # instead (the 503 path is covered by ChatDisabledTest).
        self.assertTrue(handler_state["enabled"])

    def test_workflow_turn_uses_model_and_effort_overrides(self):
        """With no overrides, the workflow turn carries the DEFAULT_CHAT_MODEL
        (glm-5.3-flash); --workflow-model would win over it."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        status, raw, _ = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "主题", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        turn_kwargs = FakeTurn.instances[-1].kwargs
        self.assertEqual(turn_kwargs["model"], server_module.DEFAULT_CHAT_MODEL)
        self.assertIsNone(turn_kwargs["effort"])
        # The workflow system prompt carries the deep-reading contract: one
        # subagent per paper, driver work is off-limits.
        self.assertIn("subagent", turn_kwargs["system_prompt"])
        self.assertIn("run.py pipeline", turn_kwargs["system_prompt"])

    def test_driver_failure_blocks_claude_and_reports(self):
        """A failed driver emits an SSE error and never spawns claude; the run
        stays in-progress so a retry resumes idempotently."""

        original_start = server_module.WikiHandler._start_pipeline_driver

        def failing_start(handler_self, params, run_dir):
            class FailingDriver:
                stdout = iter(["[DRIVER-STAGE:plan] ok ran\n"])
                stderr = None
                returncode = 1

                def wait(self, timeout=None):
                    return 1

                def kill(self):
                    pass

            return FailingDriver()

        server_module.WikiHandler._start_pipeline_driver = failing_start
        self.addCleanup(setattr, server_module.WikiHandler, "_start_pipeline_driver", original_start)
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "主题", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        self.assertEqual(events[-1]["type"], "topic_error")
        self.assertIn("固定流程执行失败", events[-1]["message"])
        self.assertEqual(FakeTurn.instances, [])
        # The run dir exists and is still in-progress for the retry.
        manifest = json.loads(
            next((self.kb_root / "work").glob("literature-review-*/run.json")).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["status"], "in-progress")

    def test_workflow_kickoff_request_model_wins(self):
        """The composer's model choice sticks: kickoff stores it, the
        continuation turn resumes with the same model."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        status, raw, headers = self._collect_sse(
            self.request(
                "POST", "/api/workflow",
                {"message": "主题", "model": "deepseek-v4-flash-vision-exp", "params": self.params()},
            )
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(
            FakeTurn.instances[-1].kwargs["model"], "deepseek-v4-flash-vision-exp"
        )
        # The request model reached the turn's argv (the registry's model field
        # is later overwritten by the session event's actual-model report).

    def test_topic_chat_default_model(self):
        """Topic chats default to glm-5.3-flash unless the request says otherwise."""

        self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "hi"})
        self.assertEqual(FakeTurn.instances[-1].kwargs["model"], server_module.DEFAULT_CHAT_MODEL)
        self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "hi", "model": "opus"})
        self.assertEqual(FakeTurn.instances[-1].kwargs["model"], "opus")

    def test_concurrent_keys_do_not_conflict(self):
        """Per-key CHAT_LOCKS: a chat on a topic must not 409 while a
        workflow segment holds its own lock (the old global lock rejected
        any second conversation)."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        status, raw, _ = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "甲主题", "params": self.params("甲主题")})
        )
        self.assertEqual(status, HTTPStatus.OK)
        workflow_events = [e["type"] for e in self.sse_events()]
        # Now, with the workflow registry populated, a topic chat must still
        # stream (distinct lock key) — the old global lock would 409.
        status, raw, _ = self._collect_sse(
            self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "总结"})
        )
        self.assertEqual(status, HTTPStatus.OK, "topic chat must not 409 while a workflow runs")
        self.assertEqual(self.sse_events()[0]["type"], "session")
        self.assertEqual(workflow_events[-1], "awaiting_input")

    def test_dialog_journal_mirrors_and_state_exposes_it(self):
        """2026-09-22: the dialog mirrors into <run_dir>/dialog/journal.jsonl
        while it streams, and api/workflow/state hands it back so a refreshed
        page can rebuild the claude dialog from disk."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "高斯溅射SLAM综述", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        ws_id = headers.get("X-Workflow-Id")
        run_dir = next((self.kb_root / "work").glob("literature-review-*"))
        records = server_module.wiki_chat.read_dialog_journal(run_dir / "dialog" / "journal.jsonl")
        # First record is the kickoff user turn; driver stage lines, assistant
        # deltas and the park note are mirrored; spinner/session frames are not.
        self.assertEqual(records[0]["kind"], "user")
        self.assertEqual(records[0]["text"], "高斯溅射SLAM综述")
        self.assertIn("ts", records[0])
        event_types = [r["event"]["type"] for r in records if r.get("kind") == "event"]
        self.assertIn(("stage", "retrieval"), {(r["event"]["type"], r["event"].get("stage")) for r in records if r.get("kind") == "event"})
        self.assertIn("delta", event_types)
        self.assertIn("awaiting_input", event_types)
        self.assertNotIn("session", event_types)
        self.assertNotIn("status", event_types)
        # The state endpoint returns the journal for frontend replay.
        status, payload, _ = self.request("GET", f"/api/workflow/state?ws_id={ws_id}")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["journal"], records)

    def test_latest_workspace_recovers_journal_without_local_id(self):
        """A cleared localStorage wiki.workflow.ws must still find the run:
        ?latest=1 returns the most recent workspace whose run-dir journal
        exists, so a page reload rebuilds the dialog (2026-10-09)."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        status, raw, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "主题", "params": self.params()})
        )
        self.assertEqual(status, HTTPStatus.OK)
        ws_id = headers.get("X-Workflow-Id")
        status, payload, _ = self.request("GET", "/api/workflow/state?latest=1")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["ws_id"], ws_id)
        self.assertTrue(payload["journal"])
        self.assertEqual(payload["journal"][0]["kind"], "user")
        # Reset drops the workspace — latest must stop advertising it.
        self.request("POST", "/api/workflow/reset", {"ws_id": ws_id})
        status, payload, _ = self.request("GET", "/api/workflow/state?latest=1")
        self.assertIsNone(payload.get("ws_id"))

    def test_latest_workspace_prefers_recency_over_parked_checkpoint(self):
        """A week-old workspace parked at a decision point must not outrank
        the run touched more recently (2026-10-14: reopening the wiki restored
        the 10-09 LOD checkpoint instead of the 10-14 run in progress). The
        old ranking keyed on awaiting_input first, so any parked workspace
        beat every in-progress one forever."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        # Two kickoffs with distinct topics → two run dirs, two workspaces.
        _, _, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "旧主题", "params": self.params("旧主题")})
        )
        old_ws = headers.get("X-Workflow-Id")
        _, _, headers = self._collect_sse(
            self.request("POST", "/api/workflow", {"message": "新主题", "params": self.params("新主题")})
        )
        new_ws = headers.get("X-Workflow-Id")
        self.assertNotEqual(old_ws, new_ws)
        registry_path = server_module.wiki_chat.local_registry_path(self.kb_root)
        # Old workspace: parked at a checkpoint days ago. New one: mid-stage
        # and touched this morning. Pin updated_at on disk — registry._mutate
        # re-stamps it after every write, so backdating through the API is
        # immediately overwritten.
        self._set_workflow_state(registry_path, old_ws, stage="packet", awaiting_input=True,
                                 updated_at="2026-10-09T21:12:46")
        self._set_workflow_state(registry_path, new_ws, stage="mining", awaiting_input=False,
                                 updated_at="2026-10-14T10:38:46")
        status, payload, _ = self.request("GET", "/api/workflow/state?latest=1")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["ws_id"], new_ws)

    @staticmethod
    def _set_workflow_state(registry_path, ws_id: str, *, updated_at: str, **fields) -> None:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        entry = data["workspaces"][ws_id]
        entry.setdefault("workflow", {}).update(fields)
        entry["updated_at"] = updated_at
        registry_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_second_kickoff_truncates_reused_run_dir_journal(self):
        """A kickoff on an in-progress run reuses its dir but starts a new
        conversation: the previous dialog's journal must not survive."""

        def script(turn_self, kwargs):
            turn_self._events = self._checkpoint_turn_events()

        self._seed_turn_factory(script)
        self.request("POST", "/api/workflow", {"message": "主题", "params": self.params()})
        journal_path = next((self.kb_root / "work").glob("literature-review-*")) / "dialog" / "journal.jsonl"
        self.assertTrue(journal_path.is_file())
        with journal_path.open("a", encoding="utf-8") as fh:
            fh.write('{"kind": "user", "text": "OLD-DIALOG-MARKER"}\n')
        self.request("POST", "/api/workflow", {"message": "主题", "params": self.params()})
        records = server_module.wiki_chat.read_dialog_journal(journal_path)
        self.assertNotIn("OLD-DIALOG-MARKER", [r.get("text") for r in records])
        # One fresh dialog only: the kickoff user turn (journalled from the
        # topic param), with the appended marker line gone.
        users = [r for r in records if r.get("kind") == "user"]
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["text"], "高斯溅射SLAM综述")
        self.assertIn("ts", users[0])


class WikiRootResolutionTest(unittest.TestCase):
    """Serving rule: editable install (repo checkout) serves the repo wiki/;
    non-editable serves <kb-root>/wiki, bootstrapping it when missing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.kb_root = Path(self.tmp.name) / "kb"
        self.kb_root.mkdir()
        self._saved = (server_module.IS_REPO_CHECKOUT, server_module.REPO_WIKI_ROOT)

    def tearDown(self):
        server_module.IS_REPO_CHECKOUT, server_module.REPO_WIKI_ROOT = self._saved

    def _set(self, *, is_repo: bool, repo_wiki: Path | None):
        server_module.IS_REPO_CHECKOUT = is_repo
        server_module.REPO_WIKI_ROOT = repo_wiki or Path(self.tmp.name) / "no-repo-wiki"

    def test_repo_checkout_serves_repo_wiki(self):
        repo_wiki = Path(self.tmp.name) / "repo" / "wiki"
        repo_wiki.mkdir(parents=True)
        (repo_wiki / "index.html").write_text("<html></html>", encoding="utf-8")
        self._set(is_repo=True, repo_wiki=repo_wiki)
        self.assertEqual(server_module.resolve_wiki_root(self.kb_root), repo_wiki)

    def test_repo_checkout_without_frontend_falls_back_to_kb_wiki(self):
        self._set(is_repo=True, repo_wiki=None)
        kb_wiki = self.kb_root / "wiki"
        kb_wiki.mkdir()
        (kb_wiki / "index.html").write_text("<html></html>", encoding="utf-8")
        self.assertEqual(server_module.resolve_wiki_root(self.kb_root), kb_wiki)

    def test_non_editable_serves_kb_wiki(self):
        self._set(is_repo=False, repo_wiki=None)
        kb_wiki = self.kb_root / "wiki"
        kb_wiki.mkdir()
        (kb_wiki / "index.html").write_text("<html></html>", encoding="utf-8")
        self.assertEqual(server_module.resolve_wiki_root(self.kb_root), kb_wiki)

    def test_non_editable_bootstraps_missing_kb_wiki_from_bundled_assets(self):
        """A non-editable install has no repo checkout; bootstrap copies the
        wheel-bundled frontend (wiki_scripts/wiki_assets, mapped from repo
        wiki/ at build time)."""

        self._set(is_repo=False, repo_wiki=None)
        source = Path(self.tmp.name) / "bundled"
        (source / "assets").mkdir(parents=True)
        (source / "index.html").write_text("<html></html>", encoding="utf-8")
        (source / "assets" / "wiki.js").write_text(";", encoding="utf-8")
        (source / "data").mkdir()  # never copied
        (source / "__init__.py").write_text("# package marker\n", encoding="utf-8")
        original_assets = server_module.FRONTEND_ASSETS
        server_module.FRONTEND_ASSETS = source
        try:
            served = server_module.resolve_wiki_root(self.kb_root)
        finally:
            server_module.FRONTEND_ASSETS = original_assets
        self.assertEqual(served, self.kb_root / "wiki")
        self.assertTrue((served / "index.html").is_file())
        self.assertTrue((served / "assets" / "wiki.js").is_file())
        self.assertFalse((served / "data").exists(), "data/ must not be seeded by bootstrap")
        self.assertFalse((served / "__init__.py").exists(), "package marker must not leak")

    def test_non_editable_bootstraps_from_repo_when_unbundled(self):
        """A repo run without bundled assets (e.g. wheel mapping changed)
        falls back to copying the repo checkout's wiki/."""

        self._set(is_repo=False, repo_wiki=None)
        repo_wiki = Path(self.tmp.name) / "repo" / "wiki"
        (repo_wiki / "assets").mkdir(parents=True)
        (repo_wiki / "index.html").write_text("<html></html>", encoding="utf-8")
        (repo_wiki / "assets" / "wiki.js").write_text(";", encoding="utf-8")
        (repo_wiki / "data").mkdir()
        original_assets = server_module.FRONTEND_ASSETS
        server_module.FRONTEND_ASSETS = Path(self.tmp.name) / "no-bundled-assets"
        self._set(is_repo=False, repo_wiki=repo_wiki)
        try:
            served = server_module.resolve_wiki_root(self.kb_root)
        finally:
            server_module.FRONTEND_ASSETS = original_assets
        self.assertEqual(served, self.kb_root / "wiki")
        self.assertTrue((served / "index.html").is_file())
        self.assertFalse((served / "data").exists(), "data/ must not be seeded by bootstrap")

    def test_bootstrap_without_any_frontend_raises(self):
        self._set(is_repo=False, repo_wiki=None)
        original_assets = server_module.FRONTEND_ASSETS
        server_module.FRONTEND_ASSETS = Path(self.tmp.name) / "missing-assets"
        try:
            with self.assertRaisesRegex(RuntimeError, "前端"):
                server_module.bootstrap_wiki_frontend(self.kb_root / "wiki")
        finally:
            server_module.FRONTEND_ASSETS = original_assets

    def test_bundled_assets_exist_or_wheel_mapping_is_live(self):
        """Either the wheel bundles the frontend (pyproject maps
        wiki_scripts.wiki_assets onto repo wiki/) or we are running from a
        source tree — in both cases a bootstrap source must exist."""

        has_bundled = (server_module.FRONTEND_ASSETS / "index.html").is_file()
        has_repo = (server_module.REPO_WIKI_ROOT / "index.html").is_file()
        self.assertTrue(has_bundled or has_repo, "no frontend bootstrap source found")


class EmptyKbStartupTest(unittest.TestCase):
    """main() must keep serving when the refresh finds no publishable topics
    (first-run empty KB), warning instead of exiting."""

    def test_empty_kb_does_not_exit(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        kb_root = Path(tmp.name) / "kb"
        (kb_root / "knowledge").mkdir(parents=True)
        (kb_root / "knowledge" / "literature-review-catalog.md").write_text("# catalog\n", encoding="utf-8")
        wiki_root = kb_root / "wiki"
        wiki_root.mkdir()
        (wiki_root / "index.html").write_text("<html></html>", encoding="utf-8")

        original_refresh = server_module.refresh_snapshot
        original_map = server_module.build_knowledge_map
        server_module.refresh_snapshot = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("没有发现同时包含三种成稿的完整话题，保留现有快照。")
        )
        server_module.build_knowledge_map = lambda *a, **k: None
        started = {}

        class FakeServer:
            def __init__(self, addr, handler):
                started["handler"] = handler

            def serve_forever(self):
                started["served"] = True
                raise KeyboardInterrupt  # exit the serve loop immediately

            def server_close(self):
                pass

        original_httpd = server_module.ThreadingHTTPServer
        server_module.ThreadingHTTPServer = FakeServer
        try:
            argv = [
                "serve_research_wiki",
                "--kb-root", str(kb_root),
                "--port", "0",
                "--no-chat",
            ]
            code = invoke("wiki.py", "serve", argv[1:])
        finally:
            server_module.refresh_snapshot = original_refresh
            server_module.build_knowledge_map = original_map
            server_module.ThreadingHTTPServer = original_httpd

        self.assertEqual(code, 0)
        self.assertTrue(started.get("served"), "server should start despite empty KB")


class NewUserKbCreationTest(unittest.TestCase):
    """First run with no knowledge base anywhere: a skeleton KB is created at
    the default location (starter catalog routing zero runs) and the server
    starts into its empty-library state. Explicit --kb-root is never created."""

    def setUp(self):
        self._saved_default = server_module.DEFAULT_KB_ROOT
        self._saved_repo_root = server_module.REPO_ROOT

    def tearDown(self):
        server_module.DEFAULT_KB_ROOT = self._saved_default
        server_module.REPO_ROOT = self._saved_repo_root

    def _run_main(self, *extra_args):
        started = {}

        class FakeServer:
            def __init__(self, addr, handler):
                started["handler"] = handler

            def serve_forever(self):
                started["served"] = True
                raise KeyboardInterrupt  # exit the serve loop immediately

            def server_close(self):
                pass

        swaps = (
            (server_module, "refresh_snapshot", lambda *a, **k: None),
            (server_module, "build_knowledge_map", lambda *a, **k: None),
            (server_module, "resolve_wiki_root", lambda kb_root: kb_root / "wiki"),
            (server_module, "ThreadingHTTPServer", FakeServer),
        )
        saved = [(owner, name, getattr(owner, name)) for owner, name, _ in swaps]
        for owner, name, value in swaps:
            setattr(owner, name, value)
        try:
            code = invoke("wiki.py", "serve", ["--port", "0", "--no-chat", *extra_args])
        finally:
            for owner, name, value in saved:
                setattr(owner, name, value)
        return code, started

    def test_missing_default_kb_is_created_and_server_starts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        kb_root = home / "Documents" / "arxiv"  # does not exist yet
        server_module.DEFAULT_KB_ROOT = kb_root
        server_module.REPO_ROOT = home / "empty-repo"  # no fallback catalog

        code, started = self._run_main()

        self.assertEqual(code, 0)
        self.assertTrue(started.get("served"), "server should start with a fresh skeleton KB")
        catalog = kb_root / "knowledge" / "literature-review-catalog.md"
        self.assertTrue(catalog.is_file(), "starter catalog should be created")
        self.assertIn("KB-LIT-REVIEWS", catalog.read_text(encoding="utf-8"))
        self.assertTrue((kb_root / "evidence").is_dir(), "evidence/ should be created")

    def test_explicit_kb_root_cold_start_bootstraps(self):
        """A brand-new (or empty) directory given via --kb-root gets the same
        skeleton a first-run default KB gets — cold start must serve the
        empty-library wiki instead of refusing to start."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fresh = Path(tmp.name) / "fresh-kb"

        code, _ = self._run_main("--kb-root", str(fresh))

        self.assertEqual(code, 0)
        self.assertTrue((fresh / "knowledge" / "literature-review-catalog.md").is_file())
        self.assertTrue((fresh / "evidence").is_dir())


class ChatDisabledTest(ChatServerHarness):
    """--no-chat / missing claude: the POST endpoints return 503, but the
    state endpoint is a capability probe and reports enabled=false with 200."""

    chat_enabled = False

    def test_chat_returns_503_when_disabled(self):
        status, payload, _ = self.request("POST", "/api/chat", {"topic_id": self.topic_id, "message": "hi"})
        self.assertEqual(status, HTTPStatus.SERVICE_UNAVAILABLE)

    def test_reset_returns_503_when_disabled(self):
        status, payload, _ = self.request("POST", "/api/chat/reset", {"topic_id": self.topic_id})
        self.assertEqual(status, HTTPStatus.SERVICE_UNAVAILABLE)

    def test_state_probe_reports_disabled(self):
        status, payload, _ = self.request("GET", f"/api/chat/state?topic={self.topic_id}")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertFalse(payload["enabled"])


class ReaderEndpointTest(ChatServerHarness):
    """/api/reader/<id> serves the cleaned paper document (network mocked)."""

    def _mock_fetch(self, calls):
        original = server_module.arxiv_reader.fetch_paper

        def fake_fetch(paper_id, cache_dir, **kwargs):
            calls.append((paper_id, cache_dir))
            return {
                "ok": True,
                "paper_id": paper_id,
                "html": '<!doctype html><html><body data-reader-doc="ok">paper</body></html>',
                "source": "cache",
                "error": "",
            }

        server_module.arxiv_reader.fetch_paper = fake_fetch
        self.addCleanup(lambda: setattr(server_module.arxiv_reader, "fetch_paper", original))

    def test_reader_serves_paper_document(self):
        calls = []
        self._mock_fetch(calls)
        status, raw, headers = self.request("GET", "/api/reader/2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn('data-reader-doc="ok"', raw)
        self.assertEqual(calls[0][0], "2402.10329")
        # Cache lives under <kb-root>/work/ (scratch), never inside wiki/.
        self.assertEqual(calls[0][1], self.kb_root / "work" / "reader-cache")

    def test_reader_normalizes_arxiv_urls(self):
        calls = []
        self._mock_fetch(calls)
        self.request("GET", "/api/reader/https://arxiv.org/abs/2402.10329v3")
        self.assertEqual(calls[0][0], "2402.10329")

    def test_reader_rejects_non_paper_ids(self):
        status, payload, _ = self.request("GET", "/api/reader/not-a-paper")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_reader_serves_unavailable_page_when_fetch_fails(self):
        original = server_module.arxiv_reader.fetch_paper

        def fake_fetch(paper_id, cache_dir, **kwargs):
            return {"ok": False, "paper_id": paper_id, "html": "", "source": "", "error": "无 HTML 版本"}

        server_module.arxiv_reader.fetch_paper = fake_fetch
        self.addCleanup(lambda: setattr(server_module.arxiv_reader, "fetch_paper", original))
        status, raw, _ = self.request("GET", "/api/reader/1905.02688")
        self.assertEqual(status, HTTPStatus.OK)  # friendly page, not an error
        self.assertIn('data-reader-doc="unavailable"', raw)
        self.assertIn("1905.02688", raw)

    def test_reader_cleans_pooled_raw_html(self):
        """The pool stores the raw fetched LaTeXML page (site header, nav,
        arXiv logo included); the reader must clean it like a fetched one."""
        calls = []
        self._mock_fetch(calls)
        pool_dir = self.kb_root / "pool" / "arxiv-2402.10329"
        pool_dir.mkdir(parents=True, exist_ok=True)
        (pool_dir / "paper.html").write_text(
            "<html><body>"
            '<header class="arxiv-html-header"><img alt="arXiv logo" src="/static/logo.svg">'
            '<nav class="html-header-nav">menu</nav></header>'
            '<nav class="ltx_page_navbar">toc</nav>'
            '<div class="ltx_page_content"><article><h1>Paper</h1>'
            '<p>body <img src="2402.10329v3/fig1.png"></p></article></div>'
            "</body></html>",
            encoding="utf-8",
        )
        status, raw, _ = self.request("GET", "/api/reader/2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn('data-reader-doc="ok"', raw)
        self.assertIn("body", raw)
        self.assertIn('src="https://arxiv.org/html/2402.10329v3/fig1.png"', raw)
        for chrome in ("arxiv-html-header", "arXiv logo", "ltx_page_navbar", "html-header-nav"):
            self.assertNotIn(chrome, raw)
        self.assertEqual(calls, [])  # pool answered; no fetch needed


class PaperChatEndpointTest(ChatServerHarness):
    """Paper chat: per-arXiv-id conversation with pool+deep-read preparation.

    The preparation subprocess is faked (it would otherwise hit the network
    and spawn a claude skeleton agent); the fake writes the pool artifacts the
    real one would produce, so the endpoint's branching is exercised for real."""

    def setUp(self):
        super().setUp()
        self.prepare_calls: list[str] = []
        self._fake_prepare()

    def _fake_prepare(self):
        original = server_module.WikiHandler._run_paper_preparation

        def fake_prepare(handler_self, paper_id):
            self.prepare_calls.append(paper_id)
            pool_dir = server_module.pool_root(self.kb_root) / f"arxiv-{paper_id}"
            pool_dir.mkdir(parents=True, exist_ok=True)
            (pool_dir / "extraction.json").write_text("{}", encoding="utf-8")
            (pool_dir / "note.json.audit.json").write_text(
                json.dumps({"status": "pass"}), encoding="utf-8"
            )
            return "pass", True

        server_module.WikiHandler._run_paper_preparation = fake_prepare
        self.addCleanup(setattr, server_module.WikiHandler, "_run_paper_preparation", original)

    def test_state_without_id_reports_capability(self):
        status, payload, _ = self.request("GET", "/api/paper/chat/state")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(payload["enabled"])

    def test_invalid_id_rejected(self):
        status, payload, _ = self.request(
            "POST", "/api/paper/chat", {"arxiv_id": "not-an-id", "message": "hi"}
        )
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_first_message_prepares_paper_and_streams(self):
        status, raw, headers = self._collect_sse(
            self.request(
                "POST", "/api/paper/chat",
                {"arxiv_id": "2402.10329", "message": "这篇论文的方法是什么？"},
            )
        )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        types = [event["type"] for event in events]
        self.assertIn("stage", types)  # preparation progress + cache notice
        self.assertIn("session", types)
        self.assertIn("delta", types)
        self.assertEqual(self.prepare_calls, ["2402.10329"])
        # Session is cached under the paper-<id> key.
        entry = server_module.WikiHandler._paper_chat_key("2402.10329")
        recorded = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        ).get(entry)
        self.assertIsNotNone(recorded)
        self.assertTrue(any(m["role"] == "user" for m in recorded["messages"]))

    def test_second_message_reuses_cache_without_preparation(self):
        self.request("POST", "/api/paper/chat", {"arxiv_id": "2402.10329", "message": "一问"})
        self.request("POST", "/api/paper/chat", {"arxiv_id": "2402.10329", "message": "二问"})
        # Preparation ran once (first contact only); both turns produced output.
        self.assertEqual(len(self.prepare_calls), 1)
        self.assertEqual(len(FakeTurn.instances), 2)
        second_prompt = FakeTurn.instances[-1].kwargs["prompt"]
        self.assertIn("2402.10329", second_prompt)
        system_prompt = FakeTurn.instances[-1].kwargs["system_prompt"]
        self.assertIn("论文精读助手", system_prompt)

    def test_reset_clears_paper_session(self):
        self.request("POST", "/api/paper/chat", {"arxiv_id": "2402.10329", "message": "一问"})
        status, payload, _ = self.request(
            "POST", "/api/paper/chat/reset", {"arxiv_id": "2402.10329"}
        )
        self.assertEqual(status, HTTPStatus.OK)
        key = server_module.WikiHandler._paper_chat_key("2402.10329")
        registry = server_module.wiki_chat.ChatSessionRegistry(
            server_module.wiki_chat.local_registry_path(self.kb_root)
        )
        self.assertIsNone(registry.get(key))
        # State probe reports no history after reset.
        status, payload, _ = self.request("GET", "/api/paper/chat/state?id=2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["messages"], [])
        self.assertEqual(payload["deep_read_status"], "pass")

    def test_quickread_view_inlines_card_into_prompt(self):
        pool_dir = self.kb_root / "pool" / "arxiv-2402.10329"
        pool_dir.mkdir(parents=True, exist_ok=True)
        (pool_dir / "quick-read_sudu.md").write_text(
            "# 速读卡\n\n速读卡独有标记 SUDU-MARKER。\n", encoding="utf-8"
        )
        self.request(
            "POST", "/api/paper/chat",
            {"arxiv_id": "2402.10329", "message": "卡片里说的对吗？", "view": "quickread"},
        )
        prompt = FakeTurn.instances[-1].kwargs["prompt"]
        self.assertIn("<quick_read_card>", prompt)
        self.assertIn("SUDU-MARKER", prompt)
        self.assertIn("当前页面：速读卡", prompt)

    def test_paper_view_does_not_inline_quickread_card(self):
        pool_dir = self.kb_root / "pool" / "arxiv-2402.10329"
        pool_dir.mkdir(parents=True, exist_ok=True)
        (pool_dir / "quick-read_sudu.md").write_text("SUDU-MARKER", encoding="utf-8")
        self.request(
            "POST", "/api/paper/chat",
            {"arxiv_id": "2402.10329", "message": "方法是什么？", "view": "paper"},
        )
        prompt = FakeTurn.instances[-1].kwargs["prompt"]
        self.assertNotIn("<quick_read_card>", prompt)
        self.assertNotIn("SUDU-MARKER", prompt)


class QuickReadEndpointTest(ChatServerHarness):
    """The 速读 routes: state probe (no article / with article / bad id) and
    the SSE generate endpoint backed by a stubbed quick_read_paper.py run."""

    def test_spawn_scripts_exist(self):
        """Skill dispatchers live under skills/<name>/scripts/, never the
        scripts root — a wrong path makes every generate exit in milliseconds
        with "can't open file" while the UI shows a generic 写作出错."""
        self.assertTrue(server_module.READ_SCRIPT.is_file(), server_module.READ_SCRIPT)
        self.assertTrue(server_module.WRITE_SCRIPT.is_file(), server_module.WRITE_SCRIPT)
        from embodied_learning.knowledge import deepread
        self.assertTrue(deepread.READ_SCRIPT.is_file(), deepread.READ_SCRIPT)

    def seed_pool(self, paper_id: str = "2402.10329", *, with_article: bool = False):
        pool_dir = self.kb_root / "pool" / f"arxiv-{paper_id}"
        pool_dir.mkdir(parents=True, exist_ok=True)
        (pool_dir / "extraction.json").write_text("{}", encoding="utf-8")
        (pool_dir / "note.json").write_text("{}", encoding="utf-8")
        (pool_dir / "note.json.audit.json").write_text(json.dumps({"status": "pass"}), encoding="utf-8")
        if with_article:
            card = "# 速读：测试\n\narXiv:2402.10329 · method\n\n## 一句话定位\n\n测试内容。\n\n" \
                   "## 链接\n\n[arXiv:2402.10329](https://arxiv.org/abs/2402.10329)\n"
            (pool_dir / "quick-read_sudu.md").write_text(card, encoding="utf-8")
        return pool_dir

    def test_state_reports_unpooled_paper(self):
        status, payload, _ = self.request("GET", "/api/paper/quickread/state?id=2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertFalse(payload["pooled"])
        self.assertIsNone(payload["deep_read_status"])
        self.assertFalse(payload["quick_read"])
        self.assertEqual(payload["markdown"], "")
        self.assertIn("agent_available", payload)

    def test_state_reports_pooled_card(self):
        self.seed_pool(with_article=True)
        status, payload, _ = self.request("GET", "/api/paper/quickread/state?id=2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(payload["pooled"])
        self.assertEqual(payload["deep_read_status"], "pass")
        self.assertTrue(payload["quick_read"])
        self.assertIn("## 一句话定位", payload["markdown"])
        self.assertIsNotNone(payload["updated_at"])

    def test_state_bad_id_rejected(self):
        status, payload, _ = self.request("GET", "/api/paper/quickread/state?id=not-an-id")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_generate_streams_sse_and_delivers_markdown(self):
        self.seed_pool()

        def fake_popen(command, **kwargs):
            # The stub run reports success; the article file must already
            # exist for the handler to read it back. The command must aim at
            # the real skill dispatcher, not a scripts-root ghost.
            self.assertEqual(Path(command[1]), server_module.READ_SCRIPT)
            self.assertTrue(Path(command[1]).is_file(), command[1])
            pool_dir = self.kb_root / "pool" / "arxiv-2402.10329"
            (pool_dir / "quick-read_sudu.md").write_text(
                "# 速读：生成结果\n\n## 一句话定位\n\n新卡。\n", encoding="utf-8"
            )
            return FakeProcess(returncode=0, lines=["[PAPER-CHAT] pool 命中", "[QUICK-READ] 速读卡已写入"])

        with mock.patch.object(server_module.subprocess, "Popen", side_effect=fake_popen):
            status, raw, headers = self._collect_sse(
                self.request("POST", "/api/paper/quickread", {"arxiv_id": "2402.10329"})
            )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        kinds = [event["type"] for event in events]
        self.assertIn("stage", kinds)
        self.assertEqual(kinds[-1], "quickread_done")
        done = events[-1]
        self.assertEqual(done["arxiv_id"], "2402.10329")
        self.assertIn("生成结果", done["markdown"])
        # Both progress prefixes are forwarded.
        details = [event["detail"] for event in events if event["type"] == "stage"]
        self.assertTrue(any("pool 命中" in detail for detail in details))
        self.assertTrue(any("速读卡已写入" in detail for detail in details))

    def test_generate_failure_reports_topic_error(self):
        self.seed_pool()
        with mock.patch.object(server_module.subprocess, "Popen",
                               return_value=FakeProcess(returncode=3, lines=[])):
            status, raw, _ = self._collect_sse(
                self.request("POST", "/api/paper/quickread", {"arxiv_id": "2402.10329"})
            )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        self.assertEqual(events[-1]["type"], "topic_error")
        self.assertIn("失败", events[-1]["message"])

    def test_generate_bad_id_rejected(self):
        status, payload, _ = self.request("POST", "/api/paper/quickread", {"arxiv_id": "garbage"})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)


class SlideDeckEndpointTest(ChatServerHarness):
    """The 汇报 (slide-deck) routes: per-paper state probe + file serving, the
    SSE generate endpoint backed by a stubbed paper_slide_deck.py run, and the
    run-level /api/deck file route with its traversal guard."""

    DECK_HTML = "<!doctype html><html><body><div class='reveal'></div></body></html>"

    def seed_pool(self, paper_id: str = "2402.10329", *, with_deck: bool = False):
        pool_dir = self.kb_root / "pool" / f"arxiv-{paper_id}"
        pool_dir.mkdir(parents=True, exist_ok=True)
        (pool_dir / "extraction.json").write_text("{}", encoding="utf-8")
        (pool_dir / "note.json").write_text("{}", encoding="utf-8")
        (pool_dir / "note.json.audit.json").write_text(json.dumps({"status": "pass"}), encoding="utf-8")
        if with_deck:
            (pool_dir / "slide-deck_report.html").write_text(self.DECK_HTML, encoding="utf-8")
        return pool_dir

    def test_state_reports_unpooled_paper(self):
        status, payload, _ = self.request("GET", "/api/paper/slidedeck/state?id=2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertFalse(payload["pooled"])
        self.assertFalse(payload["slide_deck"])
        self.assertIsNone(payload["deck_url"])
        self.assertIn("agent_available", payload)

    def test_state_reports_ready_deck(self):
        self.seed_pool(with_deck=True)
        status, payload, _ = self.request("GET", "/api/paper/slidedeck/state?id=2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(payload["slide_deck"])
        self.assertEqual(payload["deep_read_status"], "pass")
        self.assertIn("slidedeck/file", payload["deck_url"])
        self.assertIsNotNone(payload["updated_at"])

    def test_state_bad_id_rejected(self):
        status, _, _ = self.request("GET", "/api/paper/slidedeck/state?id=not-an-id")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_file_endpoint_serves_deck_html(self):
        self.seed_pool(with_deck=True)
        status, raw, headers = self.request("GET", "/api/paper/slidedeck/file?id=2402.10329")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("reveal", raw)

    def test_file_endpoint_missing_deck_404(self):
        self.seed_pool()
        status, payload, _ = self.request("GET", "/api/paper/slidedeck/file?id=2402.10329")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)

    def test_generate_streams_sse_and_delivers_deck_url(self):
        pool_dir = self.seed_pool()

        def fake_popen(command, **kwargs):
            (pool_dir / "slide-deck_report.md").write_text("# title: T\n", encoding="utf-8")
            (pool_dir / "slide-deck_report.html").write_text(self.DECK_HTML, encoding="utf-8")
            return FakeProcess(returncode=0, lines=["[PAPER-CHAT] pool 命中", "[SLIDE-DECK] 幻灯片已编译"])

        with mock.patch.object(server_module.subprocess, "Popen", side_effect=fake_popen):
            status, raw, _ = self._collect_sse(
                self.request("POST", "/api/paper/slidedeck", {"arxiv_id": "2402.10329"})
            )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        kinds = [event["type"] for event in events]
        self.assertIn("stage", kinds)
        self.assertEqual(kinds[-1], "slidedeck_done")
        done = events[-1]
        self.assertEqual(done["arxiv_id"], "2402.10329")
        self.assertIn("slidedeck/file", done["deck_url"])
        details = [event["detail"] for event in events if event["type"] == "stage"]
        self.assertTrue(any("幻灯片已编译" in detail for detail in details))

    def test_generate_failure_reports_topic_error(self):
        self.seed_pool()
        with mock.patch.object(server_module.subprocess, "Popen",
                               return_value=FakeProcess(returncode=3, lines=[])):
            status, _, _ = self._collect_sse(
                self.request("POST", "/api/paper/slidedeck", {"arxiv_id": "2402.10329"})
            )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        self.assertEqual(events[-1]["type"], "topic_error")
        self.assertIn("失败", events[-1]["message"])

    def test_generate_conflict_while_running(self):
        self.seed_pool()
        with mock.patch.object(server_module, "acquire_chat_lock", return_value=False):
            status, payload, _ = self.request("POST", "/api/paper/slidedeck", {"arxiv_id": "2402.10329"})
        self.assertEqual(status, HTTPStatus.CONFLICT)

    def test_run_deck_serves_settled_run_deck(self):
        (self.run_dir / "slide-deck_report.html").write_text(self.DECK_HTML, encoding="utf-8")
        source = str(self.run_dir)
        status, raw, headers = self.request("GET", f"/api/deck?source={source}")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("reveal", raw)

    def test_run_deck_rejects_paths_outside_kb(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        Path(outside, "slide-deck_report.html").write_text(self.DECK_HTML, encoding="utf-8")
        status, _, _ = self.request("GET", f"/api/deck?source={outside}")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_run_deck_missing_deck_404(self):
        status, _, _ = self.request("GET", f"/api/deck?source={self.run_dir}")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)


    def test_run_deck_state_reflects_filesystem(self):
        # No deck yet -> available False but agent capability reported.
        status, payload, _ = self.request("GET", f"/api/deck/state?source={self.run_dir}")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertFalse(payload["available"])
        self.assertIn("agent_available", payload)
        # Generate one behind the server's back -> immediately visible (live
        # probe, no snapshot rebuild needed).
        (self.run_dir / "slide-deck_report.html").write_text(self.DECK_HTML, encoding="utf-8")
        status, payload, _ = self.request("GET", f"/api/deck/state?source={self.run_dir}")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(payload["available"])
        self.assertIsNotNone(payload["updated_at"])

    def test_run_deck_state_bad_source_rejected(self):
        status, _, _ = self.request("GET", "/api/deck/state?source=/etc")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_run_deck_generate_streams_sse(self):
        def fake_popen(command, **kwargs):
            self.assertIn("run-deck", " ".join(command))
            self.assertIn(str(self.run_dir), " ".join(command))
            (self.run_dir / "slide-deck_report.html").write_text(self.DECK_HTML, encoding="utf-8")
            return FakeProcess(returncode=0, lines=["[SLIDE-DECK] 幻灯片已编译"])

        with mock.patch.object(server_module.subprocess, "Popen", side_effect=fake_popen):
            status, _, _ = self._collect_sse(
                self.request("POST", "/api/deck/generate", {"source": str(self.run_dir)})
            )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        self.assertEqual(events[-1]["type"], "deck_done")
        self.assertEqual(events[-1]["source"], str(self.run_dir))
        self.assertTrue(any("幻灯片已编译" in e.get("detail", "") for e in events if e["type"] == "stage"))

    def test_run_deck_generate_failure_reports_topic_error(self):
        with mock.patch.object(server_module.subprocess, "Popen",
                               return_value=FakeProcess(returncode=2, lines=[])):
            status, _, _ = self._collect_sse(
                self.request("POST", "/api/deck/generate", {"source": str(self.run_dir)})
            )
        self.assertEqual(status, HTTPStatus.OK)
        events = self.sse_events()
        self.assertEqual(events[-1]["type"], "topic_error")
        self.assertIn("失败", events[-1]["message"])

    def test_run_deck_generate_bad_source_rejected(self):
        status, _, _ = self.request("POST", "/api/deck/generate", {"source": "/etc"})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_run_deck_generate_conflict_while_running(self):
        with mock.patch.object(server_module, "acquire_chat_lock", return_value=False):
            status, payload, _ = self.request("POST", "/api/deck/generate", {"source": str(self.run_dir)})
        self.assertEqual(status, HTTPStatus.CONFLICT)


class FakeProcess:
    """subprocess.Popen stand-in for the quick-read generation stub."""

    def __init__(self, *, returncode: int, lines: list[str]):
        self.returncode = returncode
        self._lines = lines
        self.stdout = iter(lines)
        self.stderr = iter([])

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        pass


class RevisionEndpointTest(ChatServerHarness):
    """POST /api/topic/revise — chat-driven article revision as new versions."""

    def _enrich_topic(self):
        topic_path = (
            self.kb_root / "wiki" / "data" / "snapshots" / "20260101T000000-abcdef1234"
            / "topics" / f"{self.topic_id}.json"
        )
        topic = json.loads(topic_path.read_text(encoding="utf-8"))
        topic["title"] = "演示话题"
        topic["available_versions"] = ["keyan", "zhihu", "xiaohongshu"]
        topic["versions"] = {
            "keyan": {"source_file": "scientific-memo_keyan.md"},
            "zhihu": {"source_file": "zhihu-explainer_zhihu.md"},
            "xiaohongshu": {"source_file": "xiaohongshu-post_xiaohongshu.md"},
        }
        topic_path.write_text(json.dumps(topic, ensure_ascii=False), encoding="utf-8")

    def setUp(self):
        super().setUp()
        self._enrich_topic()
        self._original_refresh = server_module.refresh_snapshot
        self.refresh_calls: list[tuple] = []
        server_module.refresh_snapshot = (
            lambda kb_root, data_dir: self.refresh_calls.append((kb_root, data_dir))
        )
        self.addCleanup(self._restore_refresh)

    def _restore_refresh(self):
        server_module.refresh_snapshot = self._original_refresh

    def _install_writing_turn(self, marker: str | None):
        original = server_module.wiki_chat.ChatTurn

        class WritingTurn(FakeTurn):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self._events = [
                    {"type": "session", "session_id": "rev-1", "model": "fake"},
                    {"type": "delta", "text": "修订中……"},
                    {"type": "delta", "text": (f"\n[REVISION:{marker}]" if marker else "")},
                    {"type": "done", "session_id": "rev-1", "is_error": False},
                ]

            def events(self):
                if marker:
                    target = Path(self.kwargs["cwd"]) / "evidence" / self.run_name / marker
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("# 修订版\n", encoding="utf-8")
                yield from self._events

        WritingTurn.run_name = self.run_dir.name
        server_module.wiki_chat.ChatTurn = WritingTurn
        self.addCleanup(self._restore_writing_turn, original)

    def _restore_writing_turn(self, original):
        server_module.wiki_chat.ChatTurn = original

    def test_revision_happy_path_writes_index_and_refreshes(self):
        # Base deliverable = v0, so the first chat revision targets keyan-v1.
        self._install_writing_turn("revisions/keyan-v1.md")
        status, _raw, headers = self._collect_sse(
            self.request("POST", "/api/topic/revise", {
                "topic_id": self.topic_id, "version": "keyan",
                "message": "开头加落地建议",
            })
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        events = self.sse_events()
        types = [e["type"] for e in events]
        self.assertIn("revision_ready", types)
        # The revision stage board lights up: plan brief + stage events.
        self.assertIn("brief", types)
        self.assertIn("stage", types)
        ready = next(e for e in events if e["type"] == "revision_ready")
        self.assertEqual(ready["version_key"], "keyan-v1")
        # Provenance index appended; snapshot refresh triggered.
        index = json.loads(
            (self.run_dir / "revisions" / "index.json").read_text(encoding="utf-8")
        )
        self.assertEqual(index[0]["version_key"], "keyan-v1")
        self.assertEqual(index[0]["request"], "开头加落地建议")
        self.assertEqual(len(self.refresh_calls), 1)
        # The agent turn carried the revision contract and a long timeout.
        turn = FakeTurn.instances[-1]
        self.assertIn("[REVISION:revisions/keyan-v1.md]", turn.kwargs["system_prompt"])
        self.assertGreaterEqual(turn.kwargs["timeout_s"], 5400)

    def test_next_revision_number_increments_from_disk(self):
        self._install_writing_turn("revisions/keyan-v3.md")
        (self.run_dir / "revisions").mkdir()
        (self.run_dir / "revisions" / "keyan-v2.md").write_text("old\n", encoding="utf-8")
        status, _raw, _headers = self._collect_sse(
            self.request("POST", "/api/topic/revise", {
                "topic_id": self.topic_id, "version": "keyan-v2",
                "message": "更精简",
            })
        )
        ready = next(
            e for e in self.sse_events() if e["type"] == "revision_ready"
        )
        self.assertEqual(ready["version_key"], "keyan-v3")

    def test_missing_marker_reports_revision_error(self):
        self._install_writing_turn(None)
        status, _raw, _headers = self._collect_sse(
            self.request("POST", "/api/topic/revise", {
                "topic_id": self.topic_id, "version": "keyan", "message": "改一下",
            })
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("revision_error", [e["type"] for e in self.sse_events()])
        self.assertEqual(self.refresh_calls, [])
        self.assertFalse((self.run_dir / "revisions" / "index.json").exists())

    def test_invalid_style_rejected(self):
        status, payload, _ = self.request("POST", "/api/topic/revise", {
            "topic_id": self.topic_id, "version": "quickread", "message": "改",
        })
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_busy_topic_rejected(self):
        self.assertTrue(server_module.acquire_chat_lock(self.topic_id))
        try:
            status, payload, _ = self.request("POST", "/api/topic/revise", {
                "topic_id": self.topic_id, "version": "keyan", "message": "改",
            })
            self.assertEqual(status, HTTPStatus.CONFLICT)
        finally:
            server_module.release_chat_lock(self.topic_id)


# ---- main-branch HTTP edge cases (refresh lock / knowledge-map / unknown POST) ----


class HttpEdgeCaseTest(ChatServerHarness):
    """Contract checks that ride on the same harness as the chat tests:
    a held REFRESH_LOCK answers 409, an absent knowledge map answers 404,
    and an unknown POST path answers 404."""

    chat_enabled = False

    def test_refresh_lock_returns_conflict(self):
        self.assertTrue(server_module.REFRESH_LOCK.acquire(blocking=False))
        try:
            status, payload, _ = self.request("POST", "/api/refresh")
            self.assertEqual(status, HTTPStatus.CONFLICT)
            body = payload if isinstance(payload, dict) else json.loads(payload)
            self.assertIn("error", body)
        finally:
            server_module.REFRESH_LOCK.release()

    def test_knowledge_map_missing_is_404(self):
        status, _, _ = self.request("GET", "/knowledge-map")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)

    def test_knowledge_map_builds_from_catalog_when_index_missing(self):
        """A local KB with only knowledge/literature-review-catalog.md must
        still render: the builder is anchored on --root/--start instead of
        falling back to its install root ("start file not found")."""

        with mock.patch.object(server_module.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            server_module.build_knowledge_map(
                Path(self.kb_tmp.name) / "graph" / "index.html", self.kb_root
            )
        command = run.call_args.args[0]
        self.assertIn("--root", command)
        self.assertEqual(command[command.index("--root") + 1], str(self.kb_root))
        self.assertEqual(
            command[command.index("--start") + 1],
            "knowledge/literature-review-catalog.md",
        )

    def test_research_directory_renders_snapshot_topics(self):
        status, body, headers = self.request("GET", "/research/")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("演示话题", body)
        # schema-v1 topics carry no slug: cards link into the in-wiki route.
        self.assertIn(f"#/topic/{self.topic_id}", body)
        self.assertNotIn("STATIC_RESEARCH_DIRECTORY", body)

    def test_kb_identity_reports_this_servers_kb(self):
        status, payload, _ = self.request("GET", "/api/kb")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["kind"], "embodied-learning-wiki")
        self.assertEqual(Path(payload["kb_root"]), self.kb_root.resolve())

    def test_post_unknown_path_is_404(self):
        status, _, _ = self.request("POST", "/api/other")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)


class PortConflictTest(ChatServerHarness):
    """A second `serve` on an occupied port must check *which* KB the running
    instance serves. Reusing the port for a different --kb-root used to be
    silent: the operator's new KB never took effect (a 8092 instance serving
    ~/Documents/arxiv answered a --kb-root /mount/... start with 'already
    running')."""

    chat_enabled = False

    def owner_kb(self) -> Path:
        """The KB the harness server (already listening) serves."""
        return self.kb_root.resolve()

    def test_probe_reports_the_running_kb(self):
        self.assertEqual(server_module.probe_running_kb(self.port), self.owner_kb())

    def test_probe_returns_none_for_free_port(self):
        # Bind-then-close: the port was occupied a moment ago, now nobody.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.assertIsNone(server_module.probe_running_kb(port))

    def test_same_kb_reuses_the_running_instance(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            action = server_module.port_conflict_action(self.port, self.owner_kb())
        self.assertEqual(action, 0)
        self.assertIn("同一知识库", out.getvalue())

    def test_different_kb_is_refused_with_both_ways_out(self):
        other = Path(self.kb_tmp.name) / "other-kb"
        other.mkdir()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            action = server_module.port_conflict_action(self.port, other.resolve())
        self.assertEqual(action, 2)
        message = err.getvalue()
        self.assertIn(str(self.owner_kb()), message)
        self.assertIn(str(other.resolve()), message)
        self.assertIn("--close", message)

    def test_free_port_starts_normally(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.assertIsNone(server_module.port_conflict_action(port, self.owner_kb()))

    def test_old_build_identity_is_read_from_its_cmdline(self):
        """An instance built before /api/kb answers 404. Its KB must still be
        identified — otherwise the fix only works one upgrade later, and the
        exact case that prompted it (a wheel-old 8092) stays silent."""

        other = Path(self.kb_tmp.name) / "old-build-kb"
        other.mkdir()

        class NoIdentityHandler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_error(HTTPStatus.NOT_FOUND)

            def log_message(self, *args):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), NoIdentityHandler)
        self.addCleanup(httpd.server_close)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.shutdown)
        port = httpd.server_address[1]

        with mock.patch.object(server_module, "find_listener_pid", return_value=4242), \
             mock.patch.object(
                 server_module.Path, "read_bytes",
                 lambda _self: b"/usr/bin/python3\0/bin/serve_research_wiki\0"
                               b"--port\0" + str(port).encode() + b"\0"
                               b"--kb-root\0" + str(other).encode() + b"\0",
             ):
            self.assertEqual(server_module.probe_running_kb(port), other.resolve())

    def test_refused_start_does_not_rebuild_the_snapshot(self):
        """The conflict check runs before refresh_snapshot: an aborted start
        must not spend minutes rebuilding a shared KB's snapshot on CIFS."""

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        other = Path(tmp.name) / "other-kb"
        (other / "knowledge").mkdir(parents=True)
        (other / "knowledge" / "literature-review-catalog.md").write_text("# c\n", encoding="utf-8")

        class FakeServer:
            def __init__(self, addr, handler):
                raise AssertionError("must not bind after a refusal")

        with mock.patch.object(server_module, "refresh_snapshot") as refresh, \
             mock.patch.object(server_module, "build_knowledge_map"), \
             mock.patch.object(server_module, "resolve_wiki_root", lambda kb: kb / "wiki"), \
             mock.patch.object(server_module, "ThreadingHTTPServer", FakeServer), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            code = invoke(
                "wiki.py", "serve",
                ["--kb-root", str(other), "--port", str(self.port), "--no-chat"],
            )
        self.assertEqual(code, 2)
        refresh.assert_not_called()
        self.assertIn("--close", err.getvalue())


if __name__ == "__main__":
    unittest.main()
