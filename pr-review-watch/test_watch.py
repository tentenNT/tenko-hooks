#!/usr/bin/env python3
"""watch.py の判定テスト。取得は偽物に差し替え、通信はしない。"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import watch

NOW = datetime(2027, 1, 2, tzinfo=timezone.utc)


def review(rid, author="reviewer", state="COMMENTED", body="本文"):
    return {"id": rid, "user": {"login": author}, "state": state,
            "body": body, "submitted_at": "2027-01-02T00:00:00Z",
            "html_url": f"https://example.invalid/review/{rid}"}


def entry(repo="owner/repo", pr=1, baseline=None, expires=None):
    return {"repo": repo, "pr": pr, "target_chat": "chat-1",
            "registered_at": NOW.isoformat(),
            "expires_at": (expires or NOW + timedelta(days=14)).isoformat(),
            "baseline": baseline or {}}


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "watchlist.json"

    def tearDown(self):
        self.dir.cleanup()

    def write_registry(self, watches):
        self.path.write_text(json.dumps({"watches": watches}),
                             encoding="utf-8")

    def read_registry(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def run_watch(self, fetcher, dry_run=False):
        return watch.run(self.path, now=NOW, dry_run=dry_run, fetcher=fetcher,
                         self_login="self-account")

    def test_empty_registry_is_silent_without_fetch(self):
        self.write_registry([])
        decision = self.run_watch(lambda r, p: self.fail("取得してはいけない"))
        self.assertEqual(decision["action"], "silent")
        self.assertEqual(decision["reason"], "no_watches")

    def test_new_review_wakes_and_updates_baseline(self):
        self.write_registry([entry()])
        decision = self.run_watch(lambda r, p: [review(10)])
        self.assertEqual(decision["action"], "wake")
        self.assertEqual(decision["payload"]["events"][0]["kind"],
                         "new_review")
        baseline = self.read_registry()["watches"][0]["baseline"]
        self.assertIn("10", baseline)
        # 同じ状態をもう一度見ても起きない
        decision = self.run_watch(lambda r, p: [review(10)])
        self.assertEqual(decision["action"], "silent")

    def test_unchanged_is_silent(self):
        baseline = watch.normalize([review(10)], "self-account")
        self.write_registry([entry(baseline=baseline)])
        decision = self.run_watch(lambda r, p: [review(10)])
        self.assertEqual(decision["reason"], "no_change")

    def test_state_change_wakes(self):
        baseline = watch.normalize([review(10, state="APPROVED")], "self-account")
        self.write_registry([entry(baseline=baseline)])
        decision = self.run_watch(
            lambda r, p: [review(10, state="CHANGES_REQUESTED")])
        self.assertEqual(decision["payload"]["events"][0]["kind"],
                         "state_changed")

    def test_body_edit_wakes(self):
        baseline = watch.normalize([review(10, body="前")], "self-account")
        self.write_registry([entry(baseline=baseline)])
        decision = self.run_watch(lambda r, p: [review(10, body="後")])
        self.assertEqual(decision["payload"]["events"][0]["kind"],
                         "body_edited")

    def test_self_review_never_wakes(self):
        self.write_registry([entry()])
        decision = self.run_watch(
            lambda r, p: [review(10, author="self-account")])
        self.assertEqual(decision["action"], "silent")
        baseline = self.read_registry()["watches"][0]["baseline"]
        self.assertEqual(baseline, {})

    def test_fetch_failure_is_silent_and_keeps_baseline(self):
        baseline = watch.normalize([review(10)], "self-account")
        self.write_registry([entry(baseline=baseline)])

        def failing(repo, pr):
            raise RuntimeError("HTTP 403")

        decision = self.run_watch(failing)
        self.assertEqual(decision["action"], "silent")
        self.assertEqual(decision["reason"], "fetch_failed")
        kept = self.read_registry()["watches"][0]["baseline"]
        self.assertEqual(kept, baseline)

    def test_expired_entry_is_removed_without_fetch(self):
        self.write_registry([entry(expires=NOW - timedelta(seconds=1))])
        decision = self.run_watch(lambda r, p: self.fail("取得してはいけない"))
        self.assertEqual(decision["reason"], "no_watches")
        self.assertEqual(self.read_registry()["watches"], [])

    def test_dry_run_does_not_write(self):
        self.write_registry([entry()])
        before = self.path.read_text(encoding="utf-8")
        decision = self.run_watch(lambda r, p: [review(10)], dry_run=True)
        self.assertEqual(decision["action"], "wake")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_multiple_entries_keep_only_latest(self):
        older = entry(pr=1)
        newer = entry(pr=2)
        newer["registered_at"] = (NOW + timedelta(hours=1)).isoformat()
        self.write_registry([older, newer])
        fetched = []

        def fetcher(repo, pr):
            fetched.append(pr)
            return [review(20)]

        decision = self.run_watch(fetcher)
        self.assertEqual(fetched, [2])
        self.assertEqual(decision["action"], "wake")
        self.assertEqual(decision["payload"]["dropped_older"], 1)
        watches = self.read_registry()["watches"]
        self.assertEqual([w["pr"] for w in watches], [2])

    def test_register_replaces_previous(self):
        import register
        from unittest.mock import patch
        with patch.object(register, "registry_path", lambda: self.path), \
                patch.object(register, "load_self_login",
                             lambda: "self-account"), \
                patch.object(register, "fetch_reviews",
                             lambda repo, pr: [review(10)]), \
                patch("sys.argv", ["register.py", "add", "owner/repo#1",
                                   "--chat", "chat-1"]):
            register.main()
        with patch.object(register, "registry_path", lambda: self.path), \
                patch.object(register, "load_self_login",
                             lambda: "self-account"), \
                patch.object(register, "fetch_reviews",
                             lambda repo, pr: []), \
                patch("sys.argv", ["register.py", "add", "owner/other#2",
                                   "--chat", "chat-2"]):
            register.main()
        watches = self.read_registry()["watches"]
        self.assertEqual(len(watches), 1)
        self.assertEqual(watches[0]["repo"], "owner/other")
        self.assertEqual(watches[0]["pr"], 2)

    def test_corrupt_registry_wakes(self):
        self.path.write_text("{壊れたJSON", encoding="utf-8")
        decision = self.run_watch(lambda r, p: [])
        self.assertEqual(decision["action"], "wake")
        self.assertEqual(decision["reason"], "registry_error")

    def test_missing_self_login_wakes_config_error(self):
        self.write_registry([entry()])
        decision = watch.run(self.path, now=NOW,
                             fetcher=lambda r, p: [review(10)],
                             self_login="")
        self.assertEqual(decision["action"], "wake")
        self.assertEqual(decision["reason"], "config_error")

    def test_load_self_login_env_beats_config(self):
        import os
        from unittest.mock import patch
        state = Path(self.dir.name)
        (state / "config.json").write_text(
            json.dumps({"self_login": "from-config"}), encoding="utf-8")
        with patch.dict(os.environ,
                        {"PR_REVIEW_WATCH_STATE_DIR": str(state)}):
            os.environ.pop("PR_REVIEW_WATCH_SELF_LOGIN", None)
            self.assertEqual(watch.load_self_login(), "from-config")
            with patch.dict(os.environ,
                            {"PR_REVIEW_WATCH_SELF_LOGIN": "from-env"}):
                self.assertEqual(watch.load_self_login(), "from-env")

    def test_invalid_registry_entry_wakes_registry_error(self):
        for broken in (
                {"repo": "owner/repo", "pr": 1},  # expires_at 欠落
                entry(expires=None) | {"expires_at": "not-a-date"},
                entry() | {"expires_at": "2027-01-15T00:00:00"},  # TZなし
                entry() | {"pr": 0},
                entry() | {"repo": "owner"},
        ):
            self.write_registry([broken])
            decision = self.run_watch(lambda r, p: [])
            self.assertEqual(decision["action"], "wake", broken)
            self.assertEqual(decision["reason"], "registry_error", broken)

    def test_parse_target_rejects_invalid(self):
        import register
        for bad in ("/repo#1", "owner/#1", "a/b/c#1", "owner/repo#0",
                    "owner/repo#²", "owner/repo", "../repo#1"):
            with self.assertRaises(SystemExit, msg=bad):
                register.parse_target(bad)
        self.assertEqual(register.parse_target("owner/repo#12"),
                         ("owner/repo", 12))

    def test_register_without_self_login_aborts(self):
        import register
        from unittest.mock import patch
        self.write_registry([entry()])
        before = self.path.read_text(encoding="utf-8")
        with patch.object(register, "registry_path", lambda: self.path), \
                patch.object(register, "load_self_login", lambda: ""), \
                patch.object(register, "fetch_reviews",
                             lambda repo, pr: self.fail("取得してはいけない")), \
                patch("sys.argv", ["register.py", "add", "owner/repo#2",
                                   "--chat", "chat-1"]):
            with self.assertRaises(SystemExit):
                register.main()
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def fake_pages(self, page_count, next_on_last):
        """ページング取得の偽物。page_count ページ分を返す。"""
        import io
        from unittest.mock import patch

        calls = []

        class FakeResponse(io.BytesIO):
            def __init__(self, body, link):
                super().__init__(body)
                self.headers = {"Link": link} if link else {}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        def fake_urlopen(request, timeout=None):
            calls.append(request.full_url)
            page = len(calls)
            has_next = page < page_count or (next_on_last
                                             and page == page_count)
            link = (f'<https://example.invalid/page{page + 1}>; rel="next"'
                    if has_next else "")
            body = json.dumps([review(page)]).encode("utf-8")
            return FakeResponse(body, link)

        return patch.object(watch.urllib.request, "urlopen", fake_urlopen), calls

    def test_pagination_within_limit_returns_all(self):
        patcher, calls = self.fake_pages(watch.MAX_PAGES, next_on_last=False)
        with patcher:
            reviews = watch.fetch_reviews("owner/repo", 1)
        self.assertEqual(len(reviews), watch.MAX_PAGES)
        self.assertEqual(len(calls), watch.MAX_PAGES)

    def test_pagination_over_limit_raises(self):
        patcher, calls = self.fake_pages(watch.MAX_PAGES, next_on_last=True)
        with patcher:
            with self.assertRaises(RuntimeError):
                watch.fetch_reviews("owner/repo", 1)
        self.assertEqual(len(calls), watch.MAX_PAGES)

    def test_disappeared_review_is_silent(self):
        baseline = watch.normalize([review(10)], "self-account")
        self.write_registry([entry(baseline=baseline)])
        decision = self.run_watch(lambda r, p: [])
        self.assertEqual(decision["action"], "silent")
        self.assertEqual(self.read_registry()["watches"][0]["baseline"], {})


if __name__ == "__main__":
    unittest.main()
