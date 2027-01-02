#!/usr/bin/env python3
"""Webhook中継の読み取り口を確認し、対象イベントで起こす判定本体。

仕様は ../SPEC.md。設定と状態は状態ディレクトリに置く。
- config.json: {"worker_url": "...", "self_login": "..."}
- watchlist.json: pr-review-watchと同じ形式（対象PR1件と届け先）
- cursor.json: {"cursor": 連番}（このスクリプトが管理する）

対象イベントがあれば1行のJSONを標準出力へ出し、無ければ何も出さない。
読み取り失敗時は黙って終了し、カーソルを進めない。
"""
import json
import os
import pathlib
import sys
import urllib.request

STATE_DIR = pathlib.Path(
    os.environ.get("WEBHOOK_RELAY_STATE_DIR",
                   pathlib.Path.home() / "workspace/webhook-relay"))


def fetch_events(worker_url, after, opener=urllib.request.urlopen):
    url = f"{worker_url.rstrip('/')}/events?after={after}"
    with opener(url, timeout=10) as response:
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))


def is_target(event, watch, self_login):
    if event["repo"] != watch["repo"]:
        return False
    if event["event_type"] == "workflow_run":
        return True
    if event["pr_number"] != watch["pr"]:
        return False
    if (event["event_type"] == "pull_request_review"
            and event.get("actor") == self_login):
        return False
    return True


def poll(state_dir=STATE_DIR, opener=urllib.request.urlopen):
    config = json.loads((state_dir / "config.json").read_text())
    watches = json.loads(
        (state_dir / "watchlist.json").read_text()).get("watches", [])
    cursor_path = state_dir / "cursor.json"
    initial = not cursor_path.exists()
    cursor = 0 if initial else json.loads(cursor_path.read_text())["cursor"]

    try:
        data = fetch_events(config["worker_url"], cursor, opener)
        events = data["events"]
        latest = data["latest"]
    except Exception:
        return None  # 黙って次回再試行。カーソルは進めない

    if initial:
        cursor_path.write_text(json.dumps({"cursor": latest}))
        return None
    if not events:
        return None

    hits = []
    for event in events:
        for watch in watches:
            if is_target(event, watch, config.get("self_login")):
                hits.append({**event, "target_chat": watch["target_chat"]})
    # 処理できた最後のイベントまでカーソルを進める。latestは使わない
    cursor_path.write_text(
        json.dumps({"cursor": events[-1]["seq"]}))
    return hits or None


def main():
    hits = poll()
    if hits:
        print(json.dumps({"events": hits}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
