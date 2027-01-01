#!/usr/bin/env python3
"""PRレビュー更新の見張り（試作）。

登録簿JSONに載ったPRのレビュー一覧を未認証REST APIで取得し、
登録時点の基準と比較して、新しいレビュー・状態変化・本文編集が
あったときだけ wake 判定を返す。判定結果はJSONで標準出力へ出す。
フック側の薄い呼び出しが wake / silent へ翻訳する。

- 自分のアカウントのレビューは合図にしない（基準にも入れない）。
- 取得失敗では基準を更新せず、黙って次回再試行する。
- dry-run（HATCH_HOOK_DRY_RUN=1）では登録簿へ書き込まない。
- 期限切れの登録は対象から外す。登録が空ならAPIを呼ばない。
- 登録簿には最新の1件だけを置く。複数入っていたら登録時刻が最新の
  1件だけを確認し、残りは外す（消費を毎時60回に抑えるため）。
- 自分のアカウント名と登録簿は公開コードへ書かず、状態ディレクトリの
  config.json / watchlist.json に置く。環境変数で差し替え可能。
"""

import fcntl
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_BASE = "https://api.github.com"
MAX_PAGES = 10


def state_dir():
    """登録簿と設定を置くローカルの状態ディレクトリ。"""
    return Path(os.environ.get("PR_REVIEW_WATCH_STATE_DIR")
                or Path.home() / "workspace" / "pr-review-watch")


def registry_path():
    return Path(os.environ.get("PR_REVIEW_WATCH_REGISTRY")
                or state_dir() / "watchlist.json")


def load_self_login():
    """自分のアカウント名。環境変数が config.json より優先する。"""
    env_value = os.environ.get("PR_REVIEW_WATCH_SELF_LOGIN")
    if env_value:
        return env_value
    config_path = state_dir() / "config.json"
    if config_path.exists():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return ""
        if isinstance(data, dict):
            return data.get("self_login") or ""
    return ""


def body_hash(body):
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()


def normalize(reviews, self_login):
    """APIのレビュー一覧を、比較用の辞書へ正規化する。自分の分は除く。"""
    result = {}
    for review in reviews:
        author = (review.get("user") or {}).get("login") or ""
        if self_login and author == self_login:
            continue
        result[str(review["id"])] = {
            "author": author,
            "state": review.get("state") or "",
            "body_hash": body_hash(review.get("body")),
            "submitted_at": review.get("submitted_at"),
            "html_url": review.get("html_url") or "",
        }
    return result


def diff(baseline, current):
    """基準と現在の差分から、起こす理由になる変化を列挙する。"""
    events = []
    for review_id, cur in current.items():
        base = baseline.get(review_id)
        if base is None:
            kind = "new_review"
        elif base.get("state") != cur["state"]:
            kind = "state_changed"
        elif base.get("body_hash") != cur["body_hash"]:
            kind = "body_edited"
        else:
            continue
        events.append({
            "kind": kind,
            "review_id": int(review_id),
            "author": cur["author"],
            "state": cur["state"],
            "submitted_at": cur["submitted_at"],
            "html_url": cur["html_url"],
        })
    return events


def fetch_reviews(repo, pr):
    """レビュー一覧を全ページ取得する。失敗したら例外を投げる。"""
    url = f"{API_BASE}/repos/{repo}/pulls/{pr}/reviews?per_page=100"
    reviews = []
    for _ in range(MAX_PAGES):
        if url is None:
            break
        request = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "pr-review-watch-prototype",
        })
        with urllib.request.urlopen(request, timeout=10) as response:
            page = json.loads(response.read().decode("utf-8"))
            link = response.headers.get("Link") or ""
        if not isinstance(page, list):
            raise ValueError("reviews response is not a list")
        reviews.extend(page)
        url = None
        for part in link.split(","):
            if 'rel="next"' in part:
                url = part[part.index("<") + 1:part.index(">")]
    if url is not None:
        # 上限まで取得しても次ページが残る場合は不完全な一覧であり、
        # 成功として返すと基準が未取得分を含まない状態で更新されて
        # 更新を検知できなくなる。取得失敗として例外にし、
        # 基準を更新せず次回再試行へ流す。
        raise RuntimeError(
            f"reviews pagination exceeded {MAX_PAGES} pages")
    return reviews


def load_registry(path):
    if not path.exists():
        return {"watches": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("watches"), list):
        raise ValueError("registry shape is invalid")
    for watch in data["watches"]:
        if not isinstance(watch, dict):
            raise ValueError("watch entry is not an object")
        repo, pr = watch.get("repo"), watch.get("pr")
        if not isinstance(repo, str) or repo.count("/") != 1 \
                or not all(repo.split("/")):
            raise ValueError("watch repo is invalid")
        if not isinstance(pr, int) or isinstance(pr, bool) or pr < 1:
            raise ValueError("watch pr is invalid")
        parse_time(watch.get("expires_at") or "")
        if watch.get("registered_at"):
            parse_time(watch["registered_at"])
        baseline = watch.get("baseline")
        if baseline is not None and not isinstance(baseline, dict):
            raise ValueError("watch baseline is invalid")
    return data


def save_registry(path, data):
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def parse_time(text):
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return parsed


def run(registry_path, now=None, dry_run=False, fetcher=fetch_reviews,
        self_login=""):
    """1回分の判定。戻り値は {action, reason, payload} の辞書。"""
    now = now or datetime.now(timezone.utc)
    if not self_login:
        return {"action": "wake", "reason": "config_error",
                "payload": {"error": "self_login が未設定です"}}
    try:
        registry = load_registry(registry_path)
    except (ValueError, OSError) as exc:
        return {"action": "wake", "reason": "registry_error",
                "payload": {"error": str(exc)}}

    watches = registry["watches"]
    active = [w for w in watches if parse_time(w["expires_at"]) > now]
    expired = len(watches) - len(active)
    dropped = 0
    if len(active) > 1:
        latest = max(active, key=lambda w: parse_time(
            w.get("registered_at") or "1970-01-01T00:00:00+00:00"))
        dropped = len(active) - 1
        active = [latest]
    if not active:
        if expired and not dry_run:
            save_registry(registry_path, {"watches": []})
        return {"action": "silent", "reason": "no_watches",
                "payload": {"expired_removed": expired}}

    events = []
    errors = []
    for watch in active:
        try:
            current = normalize(fetcher(watch["repo"], watch["pr"]),
                                    self_login)
        except Exception as exc:  # 403・通信断・想定外JSONは次回再試行
            errors.append({"repo": watch["repo"], "pr": watch["pr"],
                           "error": f"{type(exc).__name__}: {exc}"})
            continue
        for event in diff(watch.get("baseline") or {}, current):
            event.update({"repo": watch["repo"], "pr": watch["pr"],
                          "target_chat": watch.get("target_chat")})
            events.append(event)
        watch["baseline"] = current

    if not dry_run:
        save_registry(registry_path, {"watches": active})

    if events:
        return {"action": "wake", "reason": "review_updated",
                "payload": {"events": events, "errors": errors,
                            "dropped_older": dropped}}
    reason = "fetch_failed" if errors else "no_change"
    return {"action": "silent", "reason": reason,
            "payload": {"errors": errors, "expired_removed": expired,
                        "dropped_older": dropped}}


def main():
    path = registry_path()
    dry_run = os.environ.get("HATCH_HOOK_DRY_RUN") == "1"
    if dry_run:
        # dry-runではディレクトリもロックファイルも作らない。
        decision = run(path, dry_run=True, self_login=load_self_login())
        print(json.dumps(decision, ensure_ascii=False))
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        decision = run(path, dry_run=False,
                       self_login=load_self_login())
    print(json.dumps(decision, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
