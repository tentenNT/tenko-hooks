import io
import json
import pathlib
import shutil
import tempfile
import unittest

import poll


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def opener_for(data):
    def opener(url, timeout):
        return FakeResponse(json.dumps(data).encode())
    return opener


def event(seq, **overrides):
    base = {"seq": seq, "event_type": "pull_request_review",
            "action": "submitted", "repo": "owner/repo", "pr_number": 3,
            "review_id": 10, "review_state": "approved", "actor": "owner",
            "merged": None, "conclusion": None}
    return {**base, **overrides}


class PollTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "config.json").write_text(json.dumps(
            {"worker_url": "https://example.test", "self_login": "me"}))
        (self.dir / "watchlist.json").write_text(json.dumps({"watches": [
            {"repo": "owner/repo", "pr": 3, "target_chat": "chat-1"}]}))

    def cursor(self):
        return json.loads((self.dir / "cursor.json").read_text())["cursor"]

    def test_initial_sync_does_not_wake(self):
        data = {"events": [event(1), event(2)], "latest": 2}
        hits, new_cursor = poll.poll(self.dir, opener_for(data))
        self.assertIsNone(hits)
        poll.commit_cursor(self.dir, new_cursor)
        self.assertEqual(self.cursor(), 2)

    def test_target_review_wakes_and_advances_cursor(self):
        (self.dir / "cursor.json").write_text('{"cursor": 2}')
        data = {"events": [event(3)], "latest": 3}
        hits, new_cursor = poll.poll(self.dir, opener_for(data))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["target_chat"], "chat-1")
        # 出力成功まではカーソルを進めない
        self.assertEqual(self.cursor(), 2)
        poll.commit_cursor(self.dir, new_cursor)
        self.assertEqual(self.cursor(), 3)

    def test_cursor_stops_at_last_processed_not_latest(self):
        (self.dir / "cursor.json").write_text('{"cursor": 100}')
        data = {"events": [event(101), event(102)], "latest": 350}
        _, new_cursor = poll.poll(self.dir, opener_for(data))
        poll.commit_cursor(self.dir, new_cursor)
        self.assertEqual(self.cursor(), 102)

    def test_own_review_and_other_pr_are_ignored(self):
        (self.dir / "cursor.json").write_text('{"cursor": 0}')
        data = {"events": [event(1, actor="me"), event(2, pr_number=9)],
                "latest": 2}
        hits, new_cursor = poll.poll(self.dir, opener_for(data))
        self.assertIsNone(hits)
        poll.commit_cursor(self.dir, new_cursor)
        self.assertEqual(self.cursor(), 2)

    def test_merge_and_workflow_run_wake(self):
        (self.dir / "cursor.json").write_text('{"cursor": 0}')
        data = {"events": [
            event(1, event_type="pull_request", action="closed",
                  merged=1, review_id=None),
            event(2, event_type="workflow_run", action="completed",
                  pr_number=None, conclusion="failure")], "latest": 2}
        hits, _ = poll.poll(self.dir, opener_for(data))
        self.assertEqual(len(hits), 2)

    def test_workflow_success_does_not_wake(self):
        (self.dir / "cursor.json").write_text('{"cursor": 0}')
        data = {"events": [
            event(1, event_type="workflow_run", action="completed",
                  pr_number=None, conclusion="success")], "latest": 1}
        hits, _ = poll.poll(self.dir, opener_for(data))
        self.assertFalse(hits)

    def test_workflow_conclusions(self):
        for conclusion, wakes in [
                ("failure", True), ("timed_out", True),
                ("action_required", True), ("startup_failure", True),
                ("success", False), ("cancelled", False),
                ("neutral", False), ("skipped", False)]:
            (self.dir / "cursor.json").write_text('{"cursor": 0}')
            data = {"events": [
                event(1, event_type="workflow_run", action="completed",
                      pr_number=None, conclusion=conclusion)],
                "latest": 1}
            hits, _ = poll.poll(self.dir, opener_for(data))
            self.assertEqual(bool(hits), wakes, conclusion)

    def test_fetch_events_user_agent(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["ua"] = request.get_header("User-agent")
            return FakeResponse(b'{"events":[],"latest":0}')

        poll.fetch_events("https://example.invalid", 5, opener)
        self.assertEqual(
            seen["url"], "https://example.invalid/events?after=5")
        self.assertEqual(seen["ua"], "tenko-webhook-relay/1.0")

    def test_corrupt_cursor_stops_safely(self):
        (self.dir / "cursor.json").write_text("{broken")
        data = {"events": [event(1)], "latest": 1}
        with self.assertRaises(SystemExit):
            poll.poll(self.dir, opener_for(data))
        # 破損ファイルは書き換えられず、再初期化もされない
        self.assertEqual(
            (self.dir / "cursor.json").read_text(), "{broken")

    def test_bool_cursor_stops_safely(self):
        (self.dir / "cursor.json").write_text('{"cursor": true}')
        data = {"events": [event(1)], "latest": 1}
        with self.assertRaises(SystemExit):
            poll.poll(self.dir, opener_for(data))
        self.assertEqual(
            (self.dir / "cursor.json").read_text(), '{"cursor": true}')

    def test_missing_self_login_stops_with_error(self):
        for config in ({"worker_url": "https://example.test"},
                       {"worker_url": "https://example.test",
                        "self_login": ""},
                       {"worker_url": "https://example.test",
                        "self_login": "  "}):
            (self.dir / "config.json").write_text(json.dumps(config))
            data = {"events": [event(1)], "latest": 1}
            with self.assertRaises(SystemExit, msg=config):
                poll.poll(self.dir, opener_for(data))

    def test_fetch_failure_keeps_cursor(self):
        (self.dir / "cursor.json").write_text('{"cursor": 5}')

        def broken(url, timeout):
            raise OSError("down")

        hits, new_cursor = poll.poll(self.dir, broken)
        self.assertIsNone(hits)
        self.assertIsNone(new_cursor)
        self.assertEqual(self.cursor(), 5)


if __name__ == "__main__":
    unittest.main()
