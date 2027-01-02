#!/usr/bin/env bash
# Webhook中継フック（呼び出し側）。
# このファイルが正本であり、フック定義側へ配布される実物はその写しである。
# 指示文・実行間隔・届け先はこのスクリプトの外でランタイム側が持つ。
# 呼び出し方法は bash 経由（bash <このスクリプト>）が仕様であり、
# 実行権限に依存しない。直接実行は前提としない。
#
# 環境変数による上書き:
#   WEBHOOK_RELAY_SCRIPT    判定本体 poll.py のパス
#   WEBHOOK_RELAY_STATE_DIR 設定と状態を置く状態ディレクトリ
set -euo pipefail
: "${HATCH_HOOK_RUNTIME:?HATCH_HOOK_RUNTIME is required}"
source "$HATCH_HOOK_RUNTIME"

poll_script="${WEBHOOK_RELAY_SCRIPT:-}"
if [ -z "$poll_script" ]; then
  hook_source="${BASH_SOURCE[0]:-}"
  hook_dir=""
  if [ -n "$hook_source" ]; then
    hook_dir="$(CDPATH= cd -- "$(dirname -- "$hook_source")" && pwd)"
  fi
  if [ -n "$hook_dir" ] && [ -f "$hook_dir/../poll.py" ]; then
    poll_script="$hook_dir/../poll.py"
  else
    # 配置依存の既定値。通常のclone配置を指す。
    poll_script="$HOME/workspace/github/tenko-hooks/webhook-relay/hook/poll.py"
  fi
fi

err_file="$(mktemp)"
trap 'rm -f "$err_file"' EXIT
if ! out="$(python3 "$poll_script" 2>"$err_file")"; then
  # 判定本体の失敗は取りこぼしにつながるため起こす。
  # フック自体は正常終了として扱う（exit 0）。
  wake "webhook-relay-error" "$(jq -nc --arg e "$(cat "$err_file")" '{error:$e}')"
  exit 0
fi
if [ -n "$out" ]; then
  wake "webhook-event" "$out"
else
  silent "no-target-event" '{}'
fi
