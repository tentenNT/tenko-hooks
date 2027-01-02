#!/usr/bin/env bash
# tenko-webhook-relay.sh の動作テスト。ランタイム関数はスタブ化する。
set -euo pipefail

here="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
target="$here/tenko-webhook-relay.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# ランタイムのスタブ
cat > "$tmp/runtime.sh" <<'EOF'
wake() { printf 'wake %s %s\n' "$1" "$2"; }
silent() { printf 'silent %s %s\n' "$1" "$2"; }
EOF
export HATCH_HOOK_RUNTIME="$tmp/runtime.sh"

fail=0
check() {
  local name="$1" expected="$2" actual="$3"
  if [ "$actual" = "$expected" ]; then
    echo "ok: $name"
  else
    echo "NG: $name"
    echo "  expected: $expected"
    echo "  actual:   $actual"
    fail=1
  fi
}

# 対象イベントあり → wake
cat > "$tmp/poll_hit.py" <<'EOF'
print('{"events":[{"seq":1}]}')
EOF
out="$(WEBHOOK_RELAY_SCRIPT="$tmp/poll_hit.py" bash "$target")"
check "対象イベントでwake" 'wake webhook-event {"events":[{"seq":1}]}' "$out"

# 対象イベントなし → silent
cat > "$tmp/poll_none.py" <<'EOF'
EOF
out="$(WEBHOOK_RELAY_SCRIPT="$tmp/poll_none.py" bash "$target")"
check "対象なしでsilent" 'silent no-target-event {}' "$out"

# 判定本体の失敗 → エラー通知でwake
cat > "$tmp/poll_fail.py" <<'EOF'
import sys
print("boom", file=sys.stderr)
sys.exit(1)
EOF
out="$(WEBHOOK_RELAY_SCRIPT="$tmp/poll_fail.py" bash "$target")"
check "失敗でエラー通知" 'wake webhook-relay-error {"error":"boom"}' "$out"

# パス上書きが効くこと（上書き先が使われた証拠として出力が変わる）
cat > "$tmp/poll_override.py" <<'EOF'
print('{"events":[{"seq":99}]}')
EOF
out="$(WEBHOOK_RELAY_SCRIPT="$tmp/poll_override.py" bash "$target")"
check "パス上書き" 'wake webhook-event {"events":[{"seq":99}]}' "$out"

# 既定パスの解決：上書きなし・相対配置ありで隣のpoll.pyが使われる
mkdir -p "$tmp/repo/hook/hooks"
cp "$target" "$tmp/repo/hook/hooks/"
cat > "$tmp/repo/hook/poll.py" <<'EOF'
print('{"events":[{"seq":7}]}')
EOF
out="$(env -u WEBHOOK_RELAY_SCRIPT bash "$tmp/repo/hook/hooks/tenko-webhook-relay.sh")"
check "相対配置の既定解決" 'wake webhook-event {"events":[{"seq":7}]}' "$out"

# 既定パスのフォールバック：相対配置が解決できない場合は
# $HOME/workspace/github/tenko-hooks/... のclone配置が使われる
mkdir -p "$tmp/home/workspace/github/tenko-hooks/webhook-relay/hook" "$tmp/alone"
cp "$target" "$tmp/alone/"
cat > "$tmp/home/workspace/github/tenko-hooks/webhook-relay/hook/poll.py" <<'EOF2'
print('{"events":[{"seq":42}]}')
EOF2
out="$(HOME="$tmp/home" env -u WEBHOOK_RELAY_SCRIPT HOME="$tmp/home" bash "$tmp/alone/tenko-webhook-relay.sh")"
check "clone配置へのフォールバック" 'wake webhook-event {"events":[{"seq":42}]}' "$out"

exit "$fail"
