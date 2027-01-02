#!/usr/bin/env python3
"""Webhook中継の登録簿を操作する小さな道具。

使い方:
  register.py add owner/repo#123 --chat <chat_id> [--days 14]
  register.py remove owner/repo#123
  register.py list

登録簿には最新の1件だけを置くため、新しいPRを登録すると既存の
登録はすべて外れる。同じPRの再登録は期限を延ばす。

イベントの検知はWebhook中継が行うため、登録時にGitHub APIを
呼ばない。旧ポーリング方式で必要だった基準レビューの取得は
行わない。
"""

import argparse
import fcntl
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


def state_dir():
    return Path(os.environ.get("WEBHOOK_RELAY_STATE_DIR")
                or Path.home() / "workspace" / "webhook-relay")


def registry_path():
    # poll.py と同じ解決規則にする。状態ディレクトリの指定は
    # 環境変数 WEBHOOK_RELAY_STATE_DIR のみで、登録簿の個別パス
    # 指定は持たない（登録側と判定側で参照先がずれるのを防ぐ）。
    return state_dir() / "watchlist.json"


def load_registry(path):
    if not path.exists():
        return {"watches": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(
            data.get("watches"), list):
        raise ValueError("登録簿の形式が不正です")
    return data


def save_registry(path, registry):
    # 一意な一時ファイルを同じディレクトリに作り、成功時だけ
    # os.replace で置き換える。失敗時は一時ファイルを消し、
    # 既存の登録簿はそのまま残す。
    handle, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(json.dumps(registry, ensure_ascii=False))
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def parse_target(text):
    repo, sep, number = text.rpartition("#")
    segment = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    if not sep or not re.fullmatch(segment + "/" + segment, repo) \
            or not re.fullmatch(r"[0-9]+", number) or int(number) < 1:
        raise SystemExit(f"対象は owner/repo#番号 の形で指定してください: {text}")
    return repo, int(number)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add")
    add.add_argument("target")
    add.add_argument("--chat", required=True, help="届け先チャットID")
    add.add_argument("--days", type=int, default=14, help="有効期限（日）")
    remove = sub.add_parser("remove")
    remove.add_argument("target")
    sub.add_parser("list")
    args = parser.parse_args(argv)

    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        registry = load_registry(path)
        watches = registry["watches"]

        if args.command == "list":
            for watch in watches:
                print(f"{watch['repo']}#{watch['pr']} "
                      f"chat={watch.get('target_chat')} "
                      f"expires={watch['expires_at']}")
            if not watches:
                print("登録なし")
            return 0

        repo, pr = parse_target(args.target)

        if args.command == "remove":
            watches = [w for w in watches
                       if not (w["repo"] == repo and w["pr"] == pr)]
            save_registry(path, {"watches": watches})
            print(f"解除しました: {repo}#{pr}")
            return 0

        if args.days < 1:
            raise SystemExit("--days は1以上で指定してください")
        replaced = [f"{w['repo']}#{w['pr']}" for w in watches
                    if not (w["repo"] == repo and w["pr"] == pr)]
        now = datetime.now(timezone.utc)
        watches = [{
            "repo": repo,
            "pr": pr,
            "target_chat": args.chat,
            "registered_at": now.isoformat(),
            "expires_at": (now + timedelta(days=args.days)).isoformat(),
        }]
        save_registry(path, {"watches": watches})
        print(f"登録しました: {repo}#{pr} "
              f"期限{(now + timedelta(days=args.days)).date()}")
        if replaced:
            print(f"前の登録は外しました: {', '.join(replaced)}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
