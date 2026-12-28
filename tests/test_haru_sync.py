"""No Telegram, Supabase, provider, or GitHub traffic."""
import ast
import asyncio
import base64
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import requests

from bot import archive_app
from bot.models import ContentEntry
from inbox_bot import mirror, vault


def response(data, total):
    r = Mock(headers={"Content-Range": f"0-0/{total}"})
    r.json.return_value = data
    return r


class SyncTests(unittest.TestCase):
    @patch("requests.get")
    def test_server_page_cap(self, get):
        get.side_effect = [response([{"id": "a"}], 2), response([{"id": "b"}], 2)]
        rows = mirror.rows('mock', 'key', 'owner', 'memos', 'id')
        self.assertEqual([r["id"] for r in rows], ["a", "b"])
        self.assertEqual(get.call_args.kwargs["params"]["offset"], 1)
        self.assertEqual(get.call_args.kwargs["params"]["owner"], "eq.owner")

    @patch("requests.get")
    def test_short_or_changed_page(self, get):
        for second in [response([], 2), response([{"id": "a"}], 2), response([{"id": "b"}], 3)]:
            get.side_effect = [response([{"id": "a"}], 2), second]
            with self.assertRaises(RuntimeError):
                mirror.rows('mock', 'key', 'owner', 'memos', 'id')

    def snapshot(self, body, truncated=False):
        listing = {"truncated": truncated, "tree": [
            {"path": "Archive/a.md", "type": "blob", "sha": vault.blob_sha(body)},
            {"path": "Hubs/책.md", "type": "blob", "sha": "existing"}]}
        with patch.object(mirror, "_git", side_effect=[
            {"object": {"sha": "HEAD"}}, {"tree": {"sha": "tree"}}, listing]):
            return mirror.Snapshot()

    def test_truncated_tree(self):
        with self.assertRaises(RuntimeError):
            self.snapshot("a", True)

    @patch.object(vault, "write_notes_batch")
    def test_unchanged_hubs_and_collision(self, write):
        s = self.snapshot("same")
        self.assertFalse(s.note("Archive/a.md", "same"))
        s.hubs(["책"])
        s.commit("test")
        write.assert_not_called()
        with self.assertRaises(RuntimeError):
            s.note("Archive/a.md", "different")

    @patch.object(vault, "write_notes_batch")
    def test_preserve_personal(self, write):
        header = "---\ntype: archive\narchive_id: a\n"
        tail = "\n" + mirror.PERSONAL + "\n직접 쓴 생각\n"
        body = header + 'before' + tail
        blob = {"content": base64.b64encode(body.encode()).decode()}
        with patch.object(mirror, "_git", return_value=blob):
            s = self.snapshot(body)
            self.assertFalse(s.note("Archive/a.md", header+"before\n"))
            s = self.snapshot(body)
            self.assertTrue(s.note("Archive/a.md", header+"after\n"))
            s.hubs(["영화"])
            s.commit("test")
            self.assertEqual(s.changes["Archive/a.md"], header+"after"+tail)
            self.assertEqual(write.call_args.kwargs["expected_head"], "HEAD")
            self.assertEqual(len(s.changes), 2)
            with self.assertRaises(RuntimeError):
                self.snapshot(body).note("Archive/a.md", "unrelated")

    @patch("requests.post")
    @patch("requests.get")
    def test_branch_moved(self, get, post):
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"object": {"sha": "new"}}
        with self.assertRaises(RuntimeError):
            vault.write_notes_batch({"a":"v"}, expected_head="old")
        post.assert_not_called()

    @patch.object(archive_app, "is_configured", return_value=True)
    @patch("requests.post")
    def test_backfill_and_failure(self, post, configured):
        entry = ContentEntry(id="abc")
        post.return_value.status_code = 201
        self.assertTrue(archive_app.batch_upsert([entry], missing_only=True))
        self.assertIn("ignore-duplicates", post.call_args.kwargs["headers"]["Prefer"])
        self.assertTrue(archive_app.upsert_entry(entry))
        self.assertIn("merge-duplicates", post.call_args.kwargs["headers"]["Prefer"])
        post.return_value.raise_for_status.side_effect = requests.HTTPError()
        with self.assertLogs("bot.archive_app", level="WARNING"):
            self.assertFalse(archive_app.batch_upsert([entry]))
            post.side_effect = requests.Timeout()
            self.assertFalse(archive_app.upsert_entry(entry))

    def test_status(self):
        # Load just the handlers so this test needs no Telegram SDK or credentials.
        src = Path(__file__).resolve().parents[1] / "inbox_bot/main.py"
        tree = ast.parse(src.read_text())
        tree.body = [f for f in tree.body if isinstance(f, ast.AsyncFunctionDef)
                     and f.name in {"_run_mirror", "sync_status_handler"}]
        module = SimpleNamespace(is_configured=lambda:True)
        env = dict(_sync_status={}, _now_kst=datetime.now, asyncio=asyncio,
                   _authorized=lambda _:True, art_sync=module, memo_sync=module, archive_sync=module)
        exec(compile(tree, str(src), "exec"), env)
        asyncio.run(env["_run_mirror"]("메모", lambda:(1,2)))
        with self.assertRaises(RuntimeError):
            asyncio.run(env["_run_mirror"]("아카이브", Mock(side_effect=RuntimeError("private"))))
        reply = AsyncMock()
        asyncio.run(env["sync_status_handler"](SimpleNamespace(message=SimpleNamespace(reply_text=reply)), None))
        message = reply.call_args.args[0]
        self.assertIn("변경 3개", message)
        self.assertIn("실패", message)
        self.assertNotIn("private", message)

    @patch.object(vault, "write_notes_batch")
    def test_three_mirrors(self, write):
        import importlib.util
        import inbox_bot
        fake = SimpleNamespace(_clean_tags=lambda tags:tags, _slugify=lambda s:s)
        examples = [
            ("art", [[{"id":"a","name":"작가"}], [{"id":"w","title":"작품","artist_id":"a"}]], (1,1)),
            ("memo", [[{"id":"123456","title":"메모","body":"내용"}]], (1,1)),
            ("archive", [[{"id":"abcdef","title":"책","type":"book"}]], (1,0)),
        ]
        for name, rows, counts in examples:
            with self.subTest(name=name), patch.object(inbox_bot, "capture", fake, create=True):
                path = Path(__file__).resolve().parents[1] / "inbox_bot" / (name+"_sync.py")
                spec = importlib.util.spec_from_file_location("inbox_bot.mock_"+name, path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                snapshot = self.snapshot("existing")
                with patch.object(mod,"is_configured",return_value=True), patch.object(mod,"_get",side_effect=rows), patch.object(mirror,"Snapshot",return_value=snapshot):
                    fn = getattr(mod, "sync_"+("memos" if name=="memo" else name))
                    self.assertEqual(fn(), counts)
                write.assert_called_once()
                self.assertEqual(len(snapshot.changes),sum(counts))
                write.reset_mock()
