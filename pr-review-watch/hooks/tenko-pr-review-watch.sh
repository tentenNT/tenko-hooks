#!/usr/bin/env bash
# PRレビュー見張りフック（呼び出し側）。
# このファイルが正本であり、フック定義側へ配布される実物はその写しである。
# 指示文・実行間隔・届け先はこのスクリプトの外でランタイム側が持つ。
# 呼び出し方法は bash 経由（bash <このスクリプト>）が仕様であり、
# 実行権限に依存しない。直接実行は前提としない。
#
# 環境変数による上書き:
#   PR_REVIEW_WATCH_SCRIPT    判定本体 watch.py のパス
#   PR_REVIEW_WATCH_STATE_DIR 登録簿と設定を置く状態ディレクトリ
set -euo pipefail
: "${HATCH_HOOK_RUNTIME:?HATCH_HOOK_RUNTIME is required}"
source "$HATCH_HOOK_RUNTIME"

# 判定本体の既定値は、まずこのスクリプトから見たリポジトリ相対の配置
# （hooks/ の隣）を使い、無ければ通常のclone配置を使う。
# ランタイムの実行方法では BASH_SOURCE が未設定のため、その場合は
# 相対解決を試みずclone配置へ倒す（作業ディレクトリ基準で探さない）。
watch_script="${PR_REVIEW_WATCH_SCRIPT:-}"
if [ -z "$watch_script" ]; then
  hook_source="${BASH_SOURCE[0]:-}"
  hook_dir=""
  if [ -n "$hook_source" ]; then
    hook_dir="$(CDPATH= cd -- "$(dirname -- "$hook_source")" && pwd)"
  fi
  if [ -n "$hook_dir" ] && [ -f "$hook_dir/../watch.py" ]; then
    watch_script="$hook_dir/../watch.py"
  else
    watch_script="$HOME/workspace/github/tenko-hooks/pr-review-watch/watch.py"
  fi
fi

if ! out="$(python3 "$watch_script" 2>/dev/null)"; then
  wake "invalid-decision" '{"error":"watch.py failed"}'
  exit 0
fi
action="$(printf '%s' "$out" | jq -r '.action' 2>/dev/null || true)"
reason="$(printf '%s' "$out" | jq -r '.reason' 2>/dev/null || true)"
payload="$(printf '%s' "$out" | jq -c '.payload' 2>/dev/null || true)"
if [ -z "$action" ] || [ -z "$reason" ] || [ -z "$payload" ]; then
  wake "invalid-decision" '{"error":"watch.py output is not valid JSON"}'
  exit 0
fi
case "$action" in
  wake) wake "$reason" "$payload" ;;
  silent) silent "$reason" "$payload" ;;
  *) wake "invalid-decision" "$out" ;;
esac
