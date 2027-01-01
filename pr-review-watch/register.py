#!/usr/bin/env python3
"""レビュー見張りの登録簿を操作する小さな道具（試作）。

使い方:
  register.py add owner/repo#123 --chat <chat_id> [--days 14]
  register.py remove owner/repo#123
  register.py list

add は現在のレビュー一覧を取得して基準として記録する。
登録簿には最新の1件だけを置くため、新しいPRを登録すると
既存の登録はすべて外れる。同じPRの再登録は基準を取り直し、
期限も延びる。
"""

import argparse
import fcntl
import re
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from watch import (fetch_reviews, load_registry, load_self_login,
                   normalize, registry_path, save_registry)


def parse_target(text):
    repo, sep, number = text.rpartition("#")
    segment = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    if not sep or not re.fullmatch(segment + "/" + segment, repo) \
            or not re.fullmatch(r"[0-9]+", number) or int(number) < 1:
        raise SystemExit(f"対象は owner/repo#番号 の形で指定してください: {text}")
    return repo, int(number)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add")
    add.add_argument("target")
    add.add_argument("--chat", required=True, help="届け先チャットID")
    add.add_argument("--days", type=int, default=14, help="有効期限（日）")
    remove = sub.add_parser("remove")
    remove.add_argument("target")
    sub.add_parser("list")
    args = parser.parse_args()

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
                      f"expires={watch['expires_at']} "
                      f"baseline={len(watch.get('baseline') or {})}件")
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
        self_login = load_self_login()
        if not self_login:
            raise SystemExit(
                "self_login が未設定のため登録を中止します"
                "（状態ディレクトリの config.json か"
                "環境変数 PR_REVIEW_WATCH_SELF_LOGIN で設定してください）")
        replaced = [f"{w['repo']}#{w['pr']}" for w in watches
                    if not (w["repo"] == repo and w["pr"] == pr)]
        baseline = normalize(fetch_reviews(repo, pr), self_login)
        now = datetime.now(timezone.utc)
        watches = [{
            "repo": repo,
            "pr": pr,
            "target_chat": args.chat,
            "registered_at": now.isoformat(),
            "expires_at": (now + timedelta(days=args.days)).isoformat(),
            "baseline": baseline,
        }]
        save_registry(path, {"watches": watches})
        print(f"登録しました: {repo}#{pr} 基準レビュー{len(baseline)}件 "
              f"期限{(now + timedelta(days=args.days)).date()}")
        if replaced:
            print(f"前の登録は外しました: {', '.join(replaced)}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
