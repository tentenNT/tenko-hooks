# Webhook中継

GitHub WebhookをCloudflare Workerで受け、レビュー・マージ・
Actions完了を検知する仕組み。仕様は [`SPEC.md`](SPEC.md)。

## 構成

- [`worker/`](worker/)：受信・検証・保存・読み取り口のWorkerと
  D1スキーマ。テストは `node --test worker/test/index.test.js`。
- [`hook/`](hook/)：読み取り口を確認する判定本体（Python）。
  テストは `python3 -m unittest discover -s hook`。

## デプロイ（所有者の操作）

1. CloudflareでD1データベースを作り、`worker/schema.sql` を適用する。
2. `worker/wrangler.toml` の `database_id` を実値へ置き換える
   （実値は公開コードへ戻さない）。
3. Workerへシークレット `WEBHOOK_SECRET` を設定してデプロイする。
4. リポジトリごとにWebhookを追加する（URLは
   `https://<worker>/webhook`、秘密は同じ値、購読イベントは
   Pull request reviews / Pull requests / Workflow runs、
   Content typeは `application/json`）。

## フック側の設定

状態ディレクトリ（既定 `~/workspace/webhook-relay/`）へ置く。

- `config.json`：`{"worker_url": "https://<worker>", "self_login": "..."}`
- `watchlist.json`：対象PR1件と届け先。登録は `hook/register.py`
  で行い、登録時にGitHub APIは呼ばない（基準レビューの取得は
  旧ポーリング方式の名残のため行わない）。

```bash
# PRをレビュー待ちにした時点で登録する（期限は既定14日）
python3 hook/register.py add owner/repo#123 --chat <届け先チャットID> [--days 14]

python3 hook/register.py list
python3 hook/register.py remove owner/repo#123
```

登録簿には最新の1件だけを置き、新しいPRを登録すると前の登録は
外れる。

`cursor.json` は判定本体が管理する。初回は最新連番だけを記録して
起こさない。

呼び出し側は `hook/hooks/tenko-webhook-relay.sh` である。判定本体
`poll.py` の場所は次の順で決まる。

1. 環境変数 `WEBHOOK_RELAY_SCRIPT` があればそのパス
2. 呼び出し側から見た相対配置（`hook/hooks/` の隣の `hook/poll.py`）
3. 通常のclone配置 `~/workspace/github/tenko-hooks/webhook-relay/hook/poll.py`

フック実行では `BASH_SOURCE` が未設定の場合があり、その場合は2を
試みず3へ倒れる。したがって実運用では、リポジトリを3の配置へ
cloneしておくか、`WEBHOOK_RELAY_SCRIPT` で明示する。
