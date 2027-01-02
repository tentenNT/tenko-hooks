#!/usr/bin/env python3
"""Webhook中継の読み取り口を確認し、対象イベントで起こす判定本体。

仕様は ../SPEC.md。設定と状態は状態ディレクトリに置く。
- config.json: {"worker_url": "...", "self_login": "..."}
- watchlist.json: 対象PR1件と届け先（登録は register.py）
- cursor.json: {"cursor": 連番}（このスクリプトが管理する）

対象イベントがあれば1行のJSONを標準出力へ出し、無ければ何も出さない。
読み取り失敗時は黙って終了し、カーソルを進めない。
カーソルは標準出力への書き出しが成功した後にだけ進める。保証範囲は
標準出力への書き込みまでであり、書き込み前に異常終了した場合は次回
同じイベントを再び拾う。書き込み後に受信側の処理が失敗した場合は、
この方式だけでは再通知を保証しない。
cursor.jsonが破損している場合は安全側に停止する。自動で再初期化
すると未処理イベントを取りこぼすため、明示的なエラーで終了し、
カーソルもイベントも触らない。復旧は所有者がカーソルを確認して
手作業で行う。
"""
import fcntl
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
    request = urllib.request.Request(
        url, headers={"User-Agent": "tenko-webhook-relay/1.0"})
    with opener(request, timeout=10) as response:
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))


def is_target(event, watch, self_login):
    if event["repo"] != watch["repo"]:
        return False
    if event["event_type"] == "workflow_run":
        # Actions完了は対象リポジトリ全体で拾うが、起こすのは
        # 失敗・時間切れ・要対応のときだけ（SPEC.md）。成功は
        # pushのたびに起きるため黙って流す。
        return event.get("conclusion") in (
            "failure", "timed_out", "action_required",
            "startup_failure")
    if event["pr_number"] != watch["pr"]:
        return False
    if (event["event_type"] == "pull_request_review"
            and event.get("actor") == self_login):
        return False
    return True


def write_cursor(cursor_path, cursor):
    tmp = cursor_path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps({"cursor": cursor}))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, cursor_path)


def poll(state_dir=STATE_DIR, opener=urllib.request.urlopen):
    config = json.loads((state_dir / "config.json").read_text())
    self_login = config.get("self_login")
    if not isinstance(self_login, str) or not self_login.strip():
        # 未設定のまま進むと自己レビューを除外できない。呼び出し側が
        # 失敗として起こせるよう、明確なエラーで止める。
        raise SystemExit(
            "config.jsonのself_loginが未設定です。"
            "自己レビュー除外に必要なため、設定してください。")
    watches = json.loads(
        (state_dir / "watchlist.json").read_text()).get("watches", [])
    cursor_path = state_dir / "cursor.json"
    initial = not cursor_path.exists()
    if initial:
        cursor = 0
    else:
        try:
            cursor = json.loads(cursor_path.read_text())["cursor"]
            if isinstance(cursor, bool) or not isinstance(cursor, int) \
                    or cursor < 0:
                raise ValueError("cursor must be a non-negative integer")
        except (ValueError, KeyError, TypeError) as error:
            raise SystemExit(
                f"cursor.jsonが破損しています: {error}。"
                "安全側に停止します。カーソルを確認してください。")

    try:
        data = fetch_events(config["worker_url"], cursor, opener)
        events = data["events"]
        latest = data["latest"]
    except (OSError, ValueError, KeyError):
        return None, None  # 黙って次回再試行。カーソルは進めない

    if initial:
        write_cursor(cursor_path, latest)
        return None, None
    if not events:
        return None, None

    hits = []
    for event in events:
        for watch in watches:
            if is_target(event, watch, self_login):
                hits.append({**event, "target_chat": watch["target_chat"]})
    # カーソルはここでは進めない。呼び出し側が通知出力の成功後に
    # commit_cursor で進める。latestは使わない
    return (hits or None), events[-1]["seq"]


def commit_cursor(state_dir, cursor):
    if cursor is not None:
        write_cursor(state_dir / "cursor.json", cursor)


def main():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_DIR / "poll.lock"
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0  # 多重起動時は黙って終了
        hits, new_cursor = poll()
        if hits:
            print(json.dumps({"events": hits}, ensure_ascii=False),
                  flush=True)
        commit_cursor(STATE_DIR, new_cursor)
    return 0


if __name__ == "__main__":
    sys.exit(main())
