#!/usr/bin/env python3
"""禁止語検索（ローカル実行のみ）。

公開リポジトリへpushする前に、差分やPR本文へ私的な名前や固有IDが
混入していないかを決定的に確認する。禁止語一覧そのものは公開コードへ
置かず、ローカルのJSON設定から読む。

設定の形（JSONのリスト）:
    [
      {"label": "partner-name", "word": "…"},
      {"label": "handle", "word": "…", "boundary": true},
      {"label": "account-id", "pattern": "[0-9a-f]{32}"}
    ]

- label は出力に使う一般化した分類名。禁止語そのものは出力しない。
- word は部分一致（ASCIIは大文字小文字を区別しない）。
  boundary: true の場合は単語境界での一致に限る。
- pattern は正規表現として使う。

終了コード: 0=混入なし、1=混入あり、2=設定・使い方の誤り、
3=読めないファイルがあり検査が不完全（混入なしとは扱わない）。
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

DEFAULT_WORDS_FILE = "~/workspace/forbidden-word-scan/words.json"
SKIP_DIRS = {".git", "__pycache__", "node_modules"}


def load_entries(path):
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("禁止語一覧は空でないJSONリストであること")
    entries = []
    for item in data:
        if not isinstance(item, dict) or not item.get("label"):
            raise ValueError("各項目に label が必要")
        label = str(item["label"])
        if item.get("pattern"):
            regex = re.compile(str(item["pattern"]), re.IGNORECASE)
        elif item.get("word"):
            word = re.escape(str(item["word"]))
            if item.get("boundary"):
                # ASCII英数字とアンダースコアに隣接しない場合だけ一致させる
                # （日本語や記号に隣接しても拾える形）。
                word = r"(?<![A-Za-z0-9_])" + word + r"(?![A-Za-z0-9_])"
            regex = re.compile(word, re.IGNORECASE)
        else:
            raise ValueError(f"項目 {label} に word か pattern が必要")
        entries.append((label, regex))
    return entries


def scan_text(text, entries, source):
    hits = []
    seen = set()
    for label, regex in entries:
        for match in regex.finditer(text):
            number = text.count("\n", 0, match.start()) + 1
            if (number, label) not in seen:
                seen.add((number, label))
                hits.append((source, number, label))
    return sorted(hits, key=lambda hit: (hit[1], hit[2]))


def is_binary(data):
    return b"\x00" in data[:8192]


def scan_path(path, entries, visited=None):
    """(hits, skipped, excluded) を返す。

    skipped は読めずに飛ばしたもの（検査不完全）、excluded は仕様どおり
    対象外にしたもの（バイナリ、循環するディレクトリリンク）。
    """
    path = Path(path)
    if visited is None:
        visited = set()
    if path.is_dir():
        try:
            stat = path.stat()
        except OSError:
            return [], [str(path)], []
        identity = (stat.st_dev, stat.st_ino)
        if identity in visited:
            return [], [], [str(path)]
        visited = visited | {identity}
        hits, skipped, excluded = [], [], []
        try:
            children = sorted(path.iterdir())
        except OSError:
            return [], [str(path)], []
        for child in children:
            if child.name in SKIP_DIRS:
                continue
            if child.is_dir() or child.is_file() or child.is_symlink():
                # 壊れたシンボリックリンクもここで読取失敗として記録する。
                # ディレクトリへのリンクは訪問済み判定で循環を防ぐ。
                found = scan_path(child, entries, visited)
            else:
                continue
            hits.extend(found[0])
            skipped.extend(found[1])
            excluded.extend(found[2])
        return hits, skipped, excluded
    # ファイル名自体も対象にする（行番号は0として示す）。
    hits = [(str(path), 0, label) for label, regex in entries
            if regex.search(path.name)]
    try:
        data = path.read_bytes()
    except OSError:
        return hits, [str(path)], []
    if is_binary(data):
        return hits, [], [str(path)]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return hits, [str(path)], []
    return hits + scan_text(text, entries, str(path)), [], []


def main(argv=None):
    parser = argparse.ArgumentParser(description="禁止語の混入を検索する")
    parser.add_argument("paths", nargs="*", help="対象ファイル・ディレクトリ")
    parser.add_argument("--words", default=os.environ.get(
        "FORBIDDEN_WORDS_FILE", DEFAULT_WORDS_FILE),
        help="禁止語一覧JSON（既定は環境変数か状態ディレクトリ）")
    parser.add_argument("--stdin", action="store_true",
                        help="標準入力のテキストを対象にする")
    parser.add_argument("--source-name", default="stdin",
                        help="標準入力の表示名（例: PR本文）")
    args = parser.parse_args(argv)

    try:
        entries = load_entries(args.words)
    except (OSError, ValueError, re.error) as error:
        print(f"設定エラー: {error}", file=sys.stderr)
        return 2
    if not args.paths and not args.stdin:
        print("対象を指定してください", file=sys.stderr)
        return 2

    hits, skipped, excluded = [], [], []
    if args.stdin:
        hits.extend(scan_text(sys.stdin.read(), entries, args.source_name))
    for target in args.paths:
        if not Path(target).exists() and not Path(target).is_symlink():
            print(f"対象がありません: {target}", file=sys.stderr)
            return 2
        found = scan_path(target, entries)
        hits.extend(found[0])
        skipped.extend(found[1])
        excluded.extend(found[2])
    if skipped:
        print(f"読めずに飛ばしたファイル {len(skipped)} 件: "
              + ", ".join(skipped), file=sys.stderr)
    if excluded:
        print(f"対象外にしたファイル {len(excluded)} 件: "
              + ", ".join(excluded), file=sys.stderr)

    if hits:
        for source, number, label in hits:
            print(f"{source}:{number} [{label}]")
        print(f"混入 {len(hits)} 件")
        return 1
    if skipped:
        print("検査不完全（読めないファイルあり）")
        return 3
    print("混入0件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
